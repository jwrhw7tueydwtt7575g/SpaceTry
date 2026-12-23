import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from spaceforge_mvp.analysis import design
from spaceforge_mvp.analysis.attitude import gravity_gradient
from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.constants import BODIES_3D
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app

b = BODIES_3D["earth"]


def test_j2_rates_and_sun_synchronous():
    prograde = design.j2_rates(b.mu, b.radius, b.zonals[0], b.radius + 700000, 0, math.radians(51.6))
    retrograde = design.j2_rates(b.mu, b.radius, b.zonals[0], b.radius + 700000, 0, math.radians(98.2))
    assert prograde["result"]["raan_rate_rad_s"] < 0
    assert retrograde["result"]["raan_rate_rad_s"] > 0
    assert prograde["result"]["period_s"] == pytest.approx(
        2 * math.pi * math.sqrt((b.radius + 700000) ** 3 / b.mu)
    )
    sso = design.sun_synchronous_inclination(
        b.mu, b.radius, b.zonals[0], b.radius + 700000
    )
    assert 97.9 < sso["result"]["inclination_deg"] < 98.5
    # Eccentricity raises the required radius-of-perigee leverage and shifts i.
    with pytest.raises(ValueError):
        design.j2_rates(b.mu, b.radius, b.zonals[0], b.radius, 0, 0.5)
    with pytest.raises(ValueError):
        design.j2_rates(b.mu, b.radius, b.zonals[0], b.radius + 500000, 1.0, 0.5)


def test_beta_and_eclipse_geometry():
    beta = design.beta_angle([1.0, 0, 0], [0.0, 1, 0])
    assert beta["result"]["beta_rad"] == pytest.approx(0.0)
    beta_pole = design.beta_angle([1.0, 0, 0], [1.0, 0, 0])
    assert beta_pole["result"]["beta_deg"] == pytest.approx(90.0)
    r, R = b.radius + 400000, b.radius
    at_zero = design.eclipse_fraction(r, R, 0.0)["result"]["eclipse_fraction"]
    assert 0.35 < at_zero < 0.45
    critical = design.eclipse_fraction(r, R, 0.0)["result"]["critical_beta_rad"]
    assert design.eclipse_fraction(r, R, critical + 0.01)["result"]["eclipse_fraction"] == 0
    assert design.eclipse_fraction(r, R, 0.2 * critical)["result"]["eclipse_fraction"] < at_zero
    with pytest.raises(ValueError):
        design.eclipse_fraction(R, R, 0)


def test_maneuvers_and_rocket_equation():
    geo = (b.mu / b.spin**2) ** (1 / 3)
    h = design.hohmann(b.mu, b.radius + 200000, geo)["result"]
    assert h["total_delta_v_mps"] == pytest.approx(3934.7, abs=2.0)
    assert h["delta_v1_mps"] > 2000 and h["delta_v2_mps"] > 1000
    assert h["transfer_time_s"] / 3600 == pytest.approx(5.26, abs=0.02)
    assert design.hohmann(b.mu, geo, geo)["result"]["total_delta_v_mps"] == 0
    # For a very large apogee ratio, a bi-elliptic transfer can beat Hohmann.
    ratio = 100_000_000 / (b.radius + 200000)
    h_big = design.hohmann(b.mu, b.radius + 200000, 100_000_000)["result"]
    bi = design.bi_elliptic(b.mu, b.radius + 200000, 100_000_000, 800_000_000)["result"]
    assert ratio > 10 and bi["total_delta_v_mps"] < h_big["total_delta_v_mps"]
    assert bi["transfer_time_s"] > h_big["transfer_time_s"]
    assert design.plane_change(7672.0, math.radians(28.5))["result"]["delta_v_mps"] == pytest.approx(
        2 * 7672 * math.sin(math.radians(28.5) / 2)
    )
    r = design.rocket_equation(310, 125, 100)["result"]
    assert r["delta_v_mps"] == pytest.approx(310 * 9.80665 * math.log(1.25))
    p = design.propellant_for_delta_v(310, 125, r["delta_v_mps"])["result"]
    assert p["final_mass_kg"] == pytest.approx(100.0)
    with pytest.raises(ValueError):
        design.rocket_equation(0, 100, 100)
    with pytest.raises(ValueError):
        design.plane_change(7000, 4.0)


def test_lambert_zero_revolution():
    r = 7_000_000.0
    mu = b.mu
    vc = math.sqrt(mu / r)
    quarter = math.pi / 2 * math.sqrt(r**3 / mu)
    out = design.lambert(mu, [r, 0, 0], [0, r, 0], quarter)["result"]
    assert np.linalg.norm(np.array(out["v1_mps"]) - np.array([0, vc, 0])) < 1e-4
    assert np.linalg.norm(np.array(out["v2_mps"]) - np.array([-vc, 0, 0])) < 1e-4
    assert out["transfer_angle_deg"] == pytest.approx(90.0)
    back = design.lambert(mu, [r, 0, 0], [0, r, 0], 3 * quarter, prograde=False)["result"]
    assert back["transfer_angle_deg"] == pytest.approx(270.0)
    assert back["v1_mps"][1] < 0
    inc = math.radians(51.6)
    r2 = [0.0, r * math.cos(inc), r * math.sin(inc)]
    v_expected = np.array([0.0, vc * math.cos(inc), vc * math.sin(inc)])
    inclined = design.lambert(mu, [r, 0.0, 0.0], r2, quarter)["result"]
    assert np.linalg.norm(np.array(inclined["v1_mps"]) - v_expected) < 1e-4
    for args in (
        (mu, [r, 0, 0], [-r, 0, 0], quarter),
        (mu, [r, 0, 0], [0, r, 0], 1.0),
        (mu, [r, 0, 0], [0, r, 0], quarter, True, 0.0),
    ):
        with pytest.raises(ValueError):
            design.lambert(*args)


def test_communications_and_slant_range():
    loss = design.fspl(12e9, 35786000)["result"]["fspl_db"]
    assert loss == pytest.approx(205.1057, abs=0.01)
    zenith = design.slant_range(500000, math.pi / 2)["result"]["slant_range_m"]
    assert zenith == pytest.approx(500000)
    horizon = design.slant_range(500000, 0)["result"]["slant_range_m"]
    assert 2300000 < horizon < 2600000
    budget = design.link_budget(40, 5, 12e9, 35786000, 1e6, 10)["result"]
    assert budget["received_cn0_db_hz"] == pytest.approx(68.4943, abs=0.01)
    assert budget["eb_n0_db"] == pytest.approx(8.4943, abs=0.01)
    assert budget["closes"] is False
    assert budget["link_margin_db"] == pytest.approx(-1.5057, abs=0.01)
    assert design.link_budget(50, 5, 12e9, 35786000, 1e6, 10)["result"]["closes"] is True
    with pytest.raises(ValueError):
        design.slant_range(500000, -0.1)


def test_gravity_gradient_torque_and_config():
    theta = 0.2
    q = np.array([math.cos(theta / 2), 0.0, 0.0, math.sin(theta / 2)])
    inertia = np.diag([20.0, 25.0, 30.0])
    r = np.array([7_000_000.0, 0.0, 0.0])
    tau = gravity_gradient(r, q, inertia, b.mu)
    n = np.array([math.cos(theta), -math.sin(theta), 0.0])
    expected = 3 * b.mu / 7_000_000**3 * np.cross(n, inertia @ n)
    assert np.allclose(tau, expected)
    assert tau[2] < 0
    assert np.allclose(gravity_gradient(r, [1, 0, 0, 0], inertia, b.mu), 0)
    with pytest.raises(ValueError):
        gravity_gradient([0, 0, 0], q, inertia, b.mu)
    assert Config(gravity_gradient=True).gravity_gradient is True
    with pytest.raises(ValueError):
        Config(gravity_gradient="yes")
    from spaceforge_mvp.analysis.missions import simulate

    flight = simulate(
        Config(mission="sil", duration=15, gravity_gradient=True, initial_rate=0.01)
    )
    assert flight["stats"]["accepted"] > 0


def test_design_catalog_and_api(tmp_path, monkeypatch):
    catalog = design.catalog()
    names = {x["name"] for x in catalog["tools"]}
    assert {
        "j2_rates",
        "sun_synchronous_inclination",
        "beta_angle",
        "eclipse_fraction",
        "hohmann",
        "bi_elliptic",
        "plane_change",
        "rocket_equation",
        "propellant_for_delta_v",
        "slant_range",
        "fspl",
        "link_budget",
        "lambert",
        "lambert_multirev",
        "lambert_transfer_scan",
    } == names
    assert all(x["assumptions"] and x["equations"] and x["source"] for x in catalog["tools"])
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    assert api.get("design").json()["tools"]
    response = api.post(
        "design/hohmann",
        json={
            "mu_m3_s2": b.mu,
            "r1_m": b.radius + 200000,
            "r2_m": (b.mu / b.spin**2) ** (1 / 3),
        },
    )
    assert response.status_code == 200
    assert response.json()["result"]["total_delta_v_mps"] == pytest.approx(3934.7, abs=2.0)
    assert api.post("design/hohmann", json={"r1_m": 1}).status_code == 422
    assert api.post("design/hohmann", json={"mu_m3_s2": 1, "r1_m": 1, "r2_m": 2, "extra": 1}).status_code == 422
    assert api.post("design/not-a-tool", json={}).status_code == 422
    assert api.post("design/fspl", json={"frequency_hz": 12e9, "distance_m": 1e6}).is_success


def test_lambert_multirev_branches_and_validation():
    from spaceforge_mvp.analysis.forces import gravity
    from spaceforge_mvp.analysis.integrator import Solver

    r = 7_000_000.0
    mu = b.mu
    vc = math.sqrt(mu / r)
    period = math.tau * math.sqrt(r**3 / mu)
    quarter = 0.25 * period
    r1 = np.array([r, 0.0, 0.0])
    r2 = np.array([0.0, r, 0.0])

    # Exact circular 1-rev and 2-rev quarter-arc solutions.
    for revs in (1, 2):
        tof = quarter + revs * period
        left = design.lambert_multirev(mu, r1, r2, tof, revolutions=revs, branch="left")["result"]
        right = design.lambert_multirev(mu, r1, r2, tof, revolutions=revs, branch="right")["result"]
        # One of the two branches must recover the exact circular orbit velocity.
        best_err = min(
            np.linalg.norm(np.array(left["v1_mps"]) - np.array([0.0, vc, 0.0])),
            np.linalg.norm(np.array(right["v1_mps"]) - np.array([0.0, vc, 0.0])),
        )
        assert best_err < 1e-3
        # Both branches must propagate (r1, v1) accurately to r2 at time tof!
        solver = Solver(1e-11, 60.0)
        for sol in (left, right):
            y = np.r_[r1, sol["v1_mps"]]
            t = 0.0
            while t < tof:
                seg = solver.advance(
                    lambda _t, x: np.r_[x[3:], gravity(x[:3], b, 0)[0]], t, y, tof
                )
                y, t = seg.y1, seg.end
            assert np.linalg.norm(y[:3] - r2) < 5.0
            assert np.linalg.norm(y[3:] - np.array(sol["v2_mps"])) < 0.01
        assert left["universal_z"] < right["universal_z"]

    # Reject TOF below minimum feasible time, invalid rev counts, bools and branches.
    with pytest.raises(ValueError):
        design.lambert_multirev(mu, r1, r2, quarter, revolutions=1)
    for bad_kw in (
        {"revolutions": 0},
        {"revolutions": 11},
        {"revolutions": True},
        {"branch": "middle"},
    ):
        with pytest.raises(ValueError):
            design.lambert_multirev(mu, r1, r2, quarter + period, **{"revolutions": 1, **bad_kw})

    # Verify sun_synchronous_inclination optional parameter works via calculate().
    sso_custom = design.calculate(
        "sun_synchronous_inclination",
        dict(
            mu_m3_s2=b.mu,
            radius_m=b.radius,
            j2=b.zonals[0],
            semi_major_axis_m=b.radius + 700_000.0,
            eccentricity=0.0,
            target_raan_rate_rad_s=design.SUN_SYNCHRONOUS_RATE_RAD_S,
        ),
    )
    assert 97.9 < sso_custom["result"]["inclination_deg"] < 98.5

    # Huge delta-v underflow raises ValueError instead of ZeroDivisionError.
    with pytest.raises(ValueError):
        design.propellant_for_delta_v(300.0, 100.0, 1e9)


def test_lambert_transfer_scan_ranking_and_infeasible():
    r = 7_000_000.0
    mu = b.mu
    vc = math.sqrt(mu / r)
    period = math.tau * math.sqrt(r**3 / mu)
    quarter = 0.25 * period
    r1 = [r, 0.0, 0.0]
    r2 = [0.0, r, 0.0]
    tof = quarter + period
    scan = design.lambert_transfer_scan(
        mu,
        r1,
        r2,
        tof,
        max_revolutions=3,
        v1_initial_mps=[0.0, vc, 0.0],
        v2_target_mps=[-vc, 0.0, 0.0],
    )["result"]
    assert scan["ranking"] == "total_delta_v_mps"
    assert scan["limits"]["zero_thrust_coasting"] is True
    assert scan["limits"]["two_body_vacuum"] is True
    # Rev 0 + rev 1 (left/right) are feasible; rev 2 & 3 require longer TOF.
    assert scan["solution_count"] >= 3
    assert {x["revolutions"] for x in scan["infeasible_revolutions"]} >= {2, 3}
    # The exact 1-rev circular transfer must win with near-zero total delta-v.
    assert scan["best_solution"]["revolutions"] == 1
    assert scan["best_solution"]["total_delta_v_mps"] < 1e-2

    for bad_kw in ({"max_revolutions": -1}, {"max_revolutions": 11}, {"max_revolutions": True}):
        with pytest.raises(ValueError):
            design.lambert_transfer_scan(mu, r1, r2, tof, **bad_kw)
    with pytest.raises(ValueError):
        design.lambert_transfer_scan(mu, r1, r2, tof, v1_initial_mps=[1.0, 2.0])
