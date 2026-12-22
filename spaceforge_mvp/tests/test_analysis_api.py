import hashlib
import json
import time

from fastapi.testclient import TestClient

from spaceforge_mvp.analysis.identity import digest
from spaceforge_mvp.analysis.validation import validation
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app


def test_evidence():
    v = validation()
    assert (
        v["counts"]["PASS"] >= 68 and not v["counts"]["FAIL"] and v["counts"]["SKIPPED"]
    )
    for row in v["checks"]:
        if row["status"] == "SKIPPED":
            assert row["reason"]
        else:
            assert (
                row["delta"]
                == abs(row["measured"] - row["reference"])
                <= row["tolerance"]
            )
            assert row["source"] in v["sources"]


def test_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    app = create_app(SessionManager(tmp_path / "sessions"))
    api = TestClient(app, base_url="http://testserver/api/analysis/")
    assert api.get("validation").json()["counts"]["FAIL"] == 0
    for bad in [
        {"duration": -1},
        {"epoch": "2016-12-31T23:59:59Z", "duration": 2},
        {"unknown": 1},
        {"vehicle": {"dry": 0}},
        {"samples": 129},
        {"gravity_file": "../"},
    ]:
        assert api.post("runs", json=bad).status_code == 422
    assert (
        api.post(
            "runs", content='{"step":NaN}', headers={"content-type": "application/json"}
        ).status_code
        == 422
    )
    assert api.post("runs", content=b"x" * 65537).status_code == 413
    key = api.post("montecarlo", json={"samples": 2, "duration": 10}).json()["id"]
    path = "runs/" + key
    for _ in range(200):
        result = api.get(path).json()
        if result["status"] in ("complete", "error"):
            break
        time.sleep(0.05)
    assert result["status"] == "complete", result
    assert api.get("montecarlo/" + key).json() == result
    cert = api.get(path + "/certificate").json()
    raw = api.get(path + "/report").content
    assert hashlib.sha256(raw).hexdigest() == cert["sha256"]["report.json"]
    data = json.loads(raw)
    assert digest(data["config"]) == cert["spec_sha256"]
    assert b"Not flight certification" in api.get(path + "/report?format=html").content
    pdf = api.get(path + "/report?format=pdf")
    assert pdf.content.startswith(b"%PDF") if data["pdf"] else pdf.status_code == 404
    assert api.get(path + "/export?format=../").status_code == 422
    assert api.get("runs/invalid").status_code == 404
    assert api.get(path + "/export?format=csv").text.startswith("t,r,v,")
    for _ in range(12):
        res = api.post("runs", json={"duration": -1})
    assert res.status_code == 429
    app.state.product.cloud = True
    assert api.get(path + "/certificate").status_code == 401


def test_cancel_and_safe_export(tmp_path, monkeypatch):
    root = tmp_path / "analysis"
    monkeypatch.setenv("ANALYSIS_DIR", str(root))
    app = create_app(SessionManager(tmp_path / "sessions"))
    api = TestClient(app, base_url="http://testserver/api/analysis/")
    key = api.post("runs", json={"adcs": True, "duration": 3000}).json()["id"]
    path = "runs/" + key
    assert api.post(path + "/cancel").status_code == 200
    app.state.analysis.pool.shutdown()
    assert api.get(path).json()["status"] == "cancelled"
    assert api.get(path + "/report").status_code == 409
    assert api.get("config").json()["presets"]["orbiter"]["dry"] == 100
