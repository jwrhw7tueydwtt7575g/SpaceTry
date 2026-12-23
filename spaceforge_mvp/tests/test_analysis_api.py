import hashlib
import io
import json
import time
import zipfile

from fastapi.testclient import TestClient

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.identity import digest
from spaceforge_mvp.analysis.missions import simulate
from spaceforge_mvp.analysis.validation import validation
from spaceforge_mvp.analysis.validation.full_force import (
    _SampledEphemeris,
    plan,
)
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


def test_capabilities_and_evidence_pack(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    app = create_app(SessionManager(tmp_path / "sessions"))
    api = TestClient(app, base_url="http://testserver/api/analysis/")
    caps = api.get("capabilities").json()
    assert caps["notice"] == "Decision support only. Not flight certification."
    assert caps["items"] and caps["standards"]
    assert any(x["verification"] == "external_pending" for x in caps["items"])
    assert any(x["support"] == "not_supported" for x in caps["items"])
    for item in caps["items"]:
        assert item["evidence"] and item["limitation"] and item["scope"]
    assert all(s["gap"] for s in caps["standards"])

    response = api.get("evidence")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = set(archive.namelist())
    assert {
        "README.md",
        "validation.json",
        "capabilities.json",
        "standards.json",
        "open_gaps.json",
        "manifest.json",
        "sha256sums.txt",
    } <= names
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["notice"] == "Decision support only. Not flight certification."
    assert manifest["validation_generated"]
    assert manifest["files"]
    sums = archive.read("sha256sums.txt").decode()
    for line in sums.splitlines():
        sha, name = line.split("  ", 1)
        assert hashlib.sha256(archive.read(name)).hexdigest() == sha
    validation_data = json.loads(archive.read("validation.json"))
    assert validation_data["counts"]["FAIL"] == 0
    assert any(g["status"] == "SKIPPED" for g in validation_data["open_gaps"])
    assert b"Not flight certification" in archive.read("README.md")


def test_full_force_fixture_harness(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    c = Config(
        mission="orbit",
        duration=60,
        altitude_km=20000,
        degree=2,
        srp=True,
        third_body=True,
        tolerance=1e-10,
        epoch="2025-01-01T00:00:00Z",
    )
    planned = plan(c)
    provider = _SampledEphemeris(c.epoch, planned["ephemeris_knots"])
    last = simulate(c, provider=provider)["history"][-1]
    case = dict(
        name="meo_combined",
        config=planned["config"],
        initial_state=planned["initial_state"],
        final_state=last["r"] + last["v"],
        ephemeris=planned["ephemeris_knots"],
        tolerance=dict(position_m=5.0, velocity_mps=0.005),
    )
    fixture = dict(
        schema=1,
        independent=True,
        tool="TestReferenceTool",
        tool_version="1.0",
        source="Synthetic harness test only; not an external validation claim",
        command="pytest test_full_force_fixture_harness",
        generated_at="2026-12-23T00:00:00Z",
        model=dict(
            center="earth",
            gravity="zonal degree 2",
            drag=False,
            srp=True,
            third_bodies=["sun", "moon"],
            ephemeris="fixture knots",
            integrator="test",
        ),
        cases=[case],
    )
    raw = json.dumps(fixture).encode()
    path = tmp_path / "full_force.json"
    path.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    monkeypatch.setenv("SPACEFORGE_FULL_FORCE_FIXTURE", str(path))
    monkeypatch.setenv("SPACEFORGE_FULL_FORCE_SHA256", sha)
    v = validation()
    checks = [r for r in v["checks"] if r["name"].startswith("Full-force ")]
    assert len(checks) == 4 and all(r["status"] == "PASS" for r in checks)
    assert v["counts"]["FAIL"] == 0
    assert not any(
        r["name"] == "External full-force validation" and r["status"] == "SKIPPED"
        for r in v["checks"]
    )
    assert v["external_fixture"]["bound_to_expected"]
    # An unreviewed digest must fail instead of being treated as evidence.
    monkeypatch.setenv("SPACEFORGE_FULL_FORCE_SHA256", "0" * 64)
    failed = validation()
    assert failed["counts"]["FAIL"] >= 1
    assert not failed["external_fixture"]["bound_to_expected"]
    # The test harness itself must reject a fixture that claims SpaceForge is
    # its own independent oracle.
    from spaceforge_mvp.analysis.validation.full_force import verify_fixture

    fixture["tool"] = "SpaceForge"
    bad = json.dumps(fixture).encode()
    rows = verify_fixture(bad, hashlib.sha256(bad).hexdigest())
    assert all(r["status"] == "FAIL" for r in rows)


def test_external_fixture_errors_and_jobs_hardening(tmp_path, monkeypatch):
    # Symlink and oversize external fixtures must report their real error instead
    # of a misleading SHA-256 mismatch on empty bytes.
    target = tmp_path / "real.json"
    target.write_text("{}")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    monkeypatch.setenv("SPACEFORGE_FULL_FORCE_FIXTURE", str(link))
    monkeypatch.setenv("SPACEFORGE_FULL_FORCE_SHA256", "a" * 64)
    sym_res = validation()
    assert sym_res["external_fixture"]["sha256"] is None
    assert sym_res["external_fixture"]["error"] == "Fixture symlink rejected"
    assert any(
        r["status"] == "FAIL" and "symlink" in r.get("reason", "").lower()
        for r in sym_res["checks"]
    )

    big = tmp_path / "big.json"
    big.write_bytes(b" " * (2 * 1024 * 1024 + 1))
    monkeypatch.setenv("SPACEFORGE_FULL_FORCE_FIXTURE", str(big))
    big_res = validation()
    assert big_res["external_fixture"]["sha256"] is None
    assert big_res["external_fixture"]["error"] == "Fixture exceeds 2 MiB"

    # Signing-key symlink is rejected by evidence_pack.
    from spaceforge_mvp.analysis.evidence_pack import build_pack

    monkeypatch.delenv("SPACEFORGE_FULL_FORCE_FIXTURE", raising=False)
    monkeypatch.setenv("ANALYSIS_SIGNING_KEY_FILE", str(link))
    try:
        build_pack()
    except ValueError as exc:
        assert "symlink" in str(exc).lower()
    else:
        raise AssertionError("Expected symlink signing key rejection")
    monkeypatch.delenv("ANALYSIS_SIGNING_KEY_FILE", raising=False)

    # Evidence pack caches repeated builds for identical validation + key state.
    assert build_pack() == build_pack()

    # Corrupted status.json returns 404 (KeyError) instead of 500 JSONDecodeError.
    from spaceforge_mvp.analysis.jobs import Jobs, MAX_JOBS_PER_OWNER, write

    root = tmp_path / "jobs"
    jobs = Jobs(root)
    bad_id = "a" * 32
    bad_dir = root / bad_id
    bad_dir.mkdir(parents=True)
    (bad_dir / "status.json").write_text("{corrupt")
    try:
        jobs.get(bad_id, "owner1")
    except KeyError:
        pass
    else:
        raise AssertionError("Expected KeyError for corrupted status.json")

    # Per-owner quota evicts oldest terminal run rather than locking out submissions.
    for i in range(MAX_JOBS_PER_OWNER):
        jid = f"{i:032x}"
        jdir = root / jid
        jdir.mkdir()
        write(
            jdir / "status.json",
            dict(id=jid, owner="owner1", status="complete", progress=100),
        )
    jobs.cleanup("owner1")
    remaining = [
        p
        for p in root.iterdir()
        if p.name != bad_id and (p / "status.json").is_file()
    ]
    assert len(remaining) == MAX_JOBS_PER_OWNER - 1
    jobs.pool.shutdown()
