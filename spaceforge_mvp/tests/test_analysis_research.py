from pathlib import Path
import hashlib
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from examples.iers.check import check_bulletin
from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.earth_orientation import EopTable, icrf_to_itrs_matrix
from spaceforge_mvp.analysis.forces import illumination
from spaceforge_mvp.analysis.missions import simulate
from spaceforge_mvp.analysis.research import catalog, calculate
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
FINALS = (EXAMPLES / "iers/finals_excerpt.txt").read_text().splitlines()


@pytest.mark.parametrize("tool", list(catalog()))
def test_research_api(tmp_path, tool):
    api = TestClient(create_app(SessionManager(tmp_path)))
    root = "/api/analysis/research"
    tools = api.get(root).json()
    assert len(tools) == 7
    entry = tools[tool]
    data = entry["example"]
    route = root + "/" + tool
    response = api.post(route, json=data)
    assert response.status_code == 200
    assert (
        response.json()["notice"] == "Decision support only. Not flight certification."
    )
    for bad in (dict(data, extra="x"), {**data, next(iter(data)): True}, {}):
        assert api.post(route, json=bad).status_code == 422


def test_research_limits(tmp_path):
    api = TestClient(create_app(SessionManager(tmp_path)))
    root = "/api/analysis/research"
    tools = catalog()
    for tool, value in [
        ("filter_consistency", {"values": [0] * 129}),
        ("uq", {"n": 129}),
        ("geomagnetic", {"r_ecef_m": [0, True, 6771200]}),
        ("conjunction", {"v_rel_mps": [0] * 3}),
        ("gravity_field", {"degree": 7}),
    ]:
        assert (
            api.post(
                root + "/" + tool, json={**tools[tool]["example"], **value}
            ).status_code
            == 422
        )


def test_iers_ingestion():
    text = (EXAMPLES / "iers/bulletin_c72.txt").read_text()
    assert check_bulletin(text) == (2027, 1)
    for bad in (
        text.replace("-37", "-38"),
        text.replace("NO leap", "A leap"),
        text.replace("2026", "2025"),
    ):
        with pytest.raises(ValueError):
            check_bulletin(bad)
    table = EopTable.from_finals("\n".join(FINALS[4:6]))
    assert table.at(57753.5).dut1_s == pytest.approx(-0.408239)
    assert table.at(57754).dut1_s == pytest.approx(0.5912821)
    assert table.at(57754).lod_s == pytest.approx(0.0010342)
    with pytest.raises(ValueError):
        EopTable.from_finals(FINALS[0].replace(" I", " P"))
    with pytest.raises(ValueError):
        EopTable.from_finals("\n".join(FINALS))


@pytest.mark.parametrize("idx,year", [(0, 1990), (2, 2000), (6, 2025)])
def test_erfa_station(idx, year):
    erfa = pytest.importorskip("erfa")
    table = EopTable.from_finals("\n".join(FINALS[idx : idx + 2]))
    actual = icrf_to_itrs_matrix(f"{year}-01-01T12:00:00Z", table, model="iau2006")
    eop = table.at(table.mjds[0] + 0.5)
    utc = erfa.dtf2d("UTC", year, 1, 1, 12, 0, 0.0)
    tt = erfa.taitt(*erfa.utctai(*utc))
    ut1 = erfa.utcut1(*utc, eop.dut1_s)
    polar = erfa.pom00(
        eop.xp_arcsec * erfa.DAS2R, eop.yp_arcsec * erfa.DAS2R, erfa.sp00(*tt)
    )
    expected = erfa.c2tcio(erfa.c2i06a(*tt), erfa.era00(*ut1), polar)
    assert np.linalg.norm((actual - expected).T @ [6378137, 0, 0]) < 0.001


def test_earth_profile():
    sun = np.array([149597870700.0, 0, 0])
    radius = 6371008.4
    assert illumination(np.array([-7e6, 0, 0]), sun, radius) == 0
    assert illumination(np.array([7e6, 0, 0]), sun, radius) == 1
    assert 0.45 < illumination(np.array([-7e6, radius, 0]), sun, radius) < 0.55
    assert simulate(Config(version=2, adcs=True, dipole_am2=0.1, duration=5))["stats"][
        "accepted"
    ]
    for bad in (
        dict(epoch="2030-01-01T00:00:00Z"),
        dict(equator_t=0.0),
        dict(adcs=True, duration=7200),
    ):
        with pytest.raises(ValueError):
            Config(version=2, **bad)


def test_ppigrf_2025():
    for lat, lon, expected in [
        (89.9, 0, [-1279.65231014, 102.83314657, -47909.2270256]),
        (-25, -45, [8933.90503421, -15914.72910283, 6993.32895562]),
        (0, 0, [11730.76585736, -1733.93679896, 22648.35231258]),
        (-89.9, 90, [10761.26119992, -7116.41325587, -42892.31934982]),
    ]:
        a, b = np.radians([lat, lon])
        r = 6771200 * np.array(
            [np.cos(a) * np.cos(b), np.cos(a) * np.sin(b), np.sin(a)]
        )
        field = calculate("geomagnetic", dict(r_ecef_m=r.tolist(), decimal_year=2025))[
            "result"
        ]["field_nt"]
        np.testing.assert_allclose(field, expected, rtol=0, atol=1e-6)


def test_dynamic_drag():
    from spaceforge_mvp.analysis.atmosphere import SpaceWeather
    from spaceforge_mvp.analysis.external_atmosphere import (
        DynamicNRLMSISE00,
        NRLMSISE00Adapter,
    )

    queries = []

    def fake(*args):
        queries.append(args)
        return 1e-12

    atmosphere = DynamicNRLMSISE00(
        NRLMSISE00Adapter(evaluator=fake, source_label="synthetic test")
    )
    simulate(
        Config(drag=True, duration=20),
        dynamic_atmosphere=atmosphere,
        weather_at=lambda epoch: SpaceWeather(ap=10 if epoch.endswith("00Z") else 11),
    )
    for index in (0, 1, 2, 3, 6):
        assert len({row[index] for row in queries}) > 1


def test_orekit_candidate_binding():
    root = EXAMPLES / "external_vv"
    report = json.loads((root / "orekit_residuals.json").read_text())
    raw = (root / "orekit_candidate.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == report["sha256"]
    assert len(json.loads(raw)["cases"]) == 3 and len(report["rows"]) == 18
    assert "Pending" in report["review"]
    for name, item in catalog().items():
        assert "boundary" in item and "notice" in item


def test_two_body_stm():
    from spaceforge_mvp.analysis.conjunction import (
        propagate_covariance,
        coast_encounter,
    )

    x = np.array([7e6, 1000, 200, 0, 7500, 0])
    p = np.diag([100, 100, 100, 0.01, 0.01, 0.01])
    y, cov, phi = propagate_covariance(x, p, 600)
    for j in range(6):
        h = 1 if j < 3 else 0.01
        dx = h * np.eye(6)[j]
        plus, minus = (propagate_covariance(x + s * dx, p, 600)[0] for s in (1, -1))
        np.testing.assert_allclose(phi[:, j], (plus - minus) / (2 * h), atol=2e-6)
    assert np.linalg.eigvalsh(cov).min() > 0
    np.testing.assert_allclose(cov, phi @ p @ phi.T, atol=1e-8)
    risk = coast_encounter(x, x + [100, 0, 0, 0, -15000, 0], p, p, 0, 5)
    assert 0 <= risk["pc"] <= 1 and risk["along_track_time_offset_s"] == 0
    for bad in (True, 3601, float("nan")):
        with pytest.raises(ValueError):
            propagate_covariance(x, p, bad)


def test_strict_json_boundary(tmp_path):
    api = TestClient(create_app(SessionManager(tmp_path)))
    for raw in ('{"n":10,"n":3}', '{"n":1e999}', '{"n":NaN}', "[" * 1500 + "]" * 1500):
        resp = api.post(
            "/api/analysis/research/uq",
            content=raw,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422


def test_pinned_goes19():
    pytest.importorskip("erfa")
    pytest.importorskip("sgp4")
    from examples.goes_correlation import compare

    rows, flagged = compare()
    assert (len(rows), flagged) == (1365, 74)
    errors = np.array([r[-1] for r in rows])
    assert np.mean(errors) == pytest.approx(12.591111338, abs=0.0001)
    assert np.sqrt(np.mean(errors**2)) == pytest.approx(19.79316083, abs=0.0001)


def test_teme_round_trip():
    pytest.importorskip("erfa")
    from spaceforge_mvp.analysis.io.tle import teme_gcrs

    table = EopTable.from_finals("\n".join(FINALS[6:8]))
    rv = np.array([[7000000.0, 0.0, 125.0], [0.0, 7500.0, 15.0]])
    epoch = "2025-01-01T12:00:00Z"
    pos, vel = teme_gcrs(*rv, epoch, table)
    np.testing.assert_allclose(
        teme_gcrs(pos, vel, epoch, table, inverse=True), rv, atol=1e-6, rtol=0
    )


def test_apophis_correction_diagnostic():
    from spaceforge_mvp.mission.encounters import closest

    data = json.loads(
        (EXAMPLES.parent / "docs/benchmarks/apophis_corrections.json").read_text()
    )
    for row in data["rows"]:
        _, distance, _ = closest(np.array(row["states"]), data["step_s"])
        assert (distance - data["cad_km"]) * 1000 == pytest.approx(
            row["residual_m"], abs=0.0001
        )
