import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.estimation import (
    AttitudeMEKF,
    OrbitEKF,
    _is_psd,
    _skew,
    parse_estimation_request,
    quaternion_error_angle_rad,
    run_attitude_mekf,
    run_orbit_ekf,
)
from spaceforge_mvp.analysis.frames import matrix, multiply, unit
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app


def test_vector_jacobian_matches_finite_differences():
    q = unit(np.array([0.8, -0.2, 0.4, 0.3]))
    ref = np.array([0.3, -0.7, 0.65])
    z0 = matrix(q).T @ ref
    H_analytic = _skew(z0)
    eps = 1e-7
    H_fd = np.zeros((3, 3))
    for j in range(3):
        d = np.zeros(3)
        d[j] = eps
        qp = unit(multiply(q, np.array([1.0, 0.5 * d[0], 0.5 * d[1], 0.5 * d[2]])))
        qm = unit(multiply(q, np.array([1.0, -0.5 * d[0], -0.5 * d[1], -0.5 * d[2]])))
        H_fd[:, j] = ((matrix(qp).T @ ref) - (matrix(qm).T @ ref)) / (2.0 * eps)
    assert np.allclose(H_analytic, H_fd, atol=1e-7, rtol=1e-6)


def test_attitude_mekf_convergence_dropout_determinism_and_gating():
    cfg = Config(
        mission="orbit",
        duration=120.0,
        step=2.0,
        initial_rate=0.01,
        adcs=True,
    )
    a = run_attitude_mekf(cfg, sample_count=60, seed=11, initial_att_error_rad=0.1)
    b = run_attitude_mekf(cfg, sample_count=60, seed=11, initial_att_error_rad=0.1)
    assert a == b  # deterministic seed
    assert a["notice"].startswith("Decision support only.")
    assert a["covariance_psd_all_steps"] is True
    assert a["final_attitude_error_deg"] < 0.25
    assert a["final_attitude_error_deg"] < a["initial_attitude_error_deg"] * 0.1
    assert a["final_bias_error_rad_s"] < 0.001

    # Dropout window: covariance grows during outage, then contracts on recovery.
    drop = run_attitude_mekf(
        cfg,
        sample_count=60,
        seed=11,
        initial_att_error_rad=0.05,
        dropout_windows=[
            {"sensor": "star", "start_s": 30.0, "end_s": 60.0},
            {"sensor": "sun", "start_s": 30.0, "end_s": 60.0},
            {"sensor": "mag", "start_s": 30.0, "end_s": 60.0},
        ],
    )
    assert drop["dropped_counts"]["star"] > 0
    assert drop["covariance_psd_all_steps"] is True
    pre = [h for h in drop["history"] if h["t"] < 30.0][-1]["attitude_3sigma_deg"]
    mid = [h for h in drop["history"] if 30.0 <= h["t"] <= 60.0][-1]["attitude_3sigma_deg"]
    post = drop["history"][-1]["attitude_3sigma_deg"]
    assert mid > pre
    assert post < mid

    # Outlier rejection via Mahalanobis NIS gate.
    ekf = AttitudeMEKF(q0=[1.0, 0.0, 0.0, 0.0], att_sigma0_rad=0.01, max_nis=25.0)
    bad = ekf.update_star([0.0, 1.0, 0.0, 0.0], sigma_rad=1e-3)
    assert bad["accepted"] is False and bad["dropped"] is False
    assert bad["nis"] > 25.0
    assert quaternion_error_angle_rad([1.0, 0.0, 0.0, 0.0], ekf.q) == pytest.approx(0.0)
    # Dropped measurement handled cleanly.
    skipped = ekf.update_star(None, sigma_rad=1e-3)
    assert skipped["dropped"] is True and skipped["accepted"] is False
    ekf.predict(None, 1.0)
    assert _is_psd(ekf.P)

    # Non-Earth body rejects magnetometer model.
    with pytest.raises(ValueError):
        run_attitude_mekf(Config(mission="orbit", body="moon", duration=30.0, step=5.0), use_mag=True)


def test_orbit_ekf_convergence_j2_dropout_and_api(tmp_path, monkeypatch):
    cfg = Config(
        mission="leo",
        duration=300.0,
        step=10.0,
        degree=2,
        tolerance=1e-9,
    )
    res = run_orbit_ekf(
        cfg,
        sample_count=31,
        seed=5,
        pos_sigma_m=15.0,
        vel_sigma_mps=0.2,
        initial_pos_error_m=500.0,
        initial_vel_error_mps=1.0,
    )
    assert res["gravity_degree_in_filter"] == 2
    assert res["covariance_psd_all_steps"] is True
    assert res["final_position_error_m"] < 40.0
    assert res["final_position_error_m"] < res["initial_position_error_m"] * 0.1
    assert res["notice"].startswith("Decision support only.")

    # Dropout window increases uncertainty, then recovers.
    dropped = run_orbit_ekf(
        cfg,
        sample_count=31,
        seed=5,
        dropout_windows=[{"sensor": "gnss", "start_s": 80.0, "end_s": 180.0}],
    )
    assert dropped["dropped_count"] > 0
    assert dropped["covariance_psd_all_steps"] is True
    pre = [h for h in dropped["history"] if h["t"] < 80.0][-1]["position_3sigma_m"]
    mid = [h for h in dropped["history"] if 80.0 <= h["t"] <= 180.0][-1]["position_3sigma_m"]
    post = dropped["history"][-1]["position_3sigma_m"]
    assert mid > pre and post < mid

    # Validation checks (NaN/Inf/bool/unknown keys/duration cap).
    with pytest.raises(ValueError):
        OrbitEKF([0, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError):
        OrbitEKF([7e6, 0, 0, 0, 7500, 0], degree=4)
    with pytest.raises(ValueError):
        parse_estimation_request("orbit", {"config": cfg.__dict__, "extra": 1})
    with pytest.raises(ValueError):
        run_orbit_ekf(cfg, sample_count=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        run_orbit_ekf(cfg, pos_sigma_m=float("nan"))

    # Analysis API smoke + negative checks.
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    info = api.get("estimation").json()
    assert info["routes"]["attitude"] == "/api/analysis/estimation/attitude"
    assert info["routes"]["orbit"] == "/api/analysis/estimation/orbit"

    att_cfg = Config(mission="orbit", duration=60.0, step=5.0, initial_rate=0.01)
    r_att = api.post("estimation/attitude", json={"config": att_cfg.__dict__, "sample_count": 13, "seed": 3})
    assert r_att.status_code == 200, r_att.text
    assert r_att.json()["covariance_psd_all_steps"] is True

    r_orb = api.post("estimation/orbit", json={"config": cfg.__dict__, "sample_count": 13, "seed": 3})
    assert r_orb.status_code == 200, r_orb.text
    assert math.isfinite(r_orb.json()["final_position_error_m"])

    assert api.post("estimation/orbit", json={"config": cfg.__dict__, "sample_count": 99999}).status_code == 422
    assert api.post("estimation/orbit", json={"config": cfg.__dict__, "bad": 1}).status_code == 422
    assert api.post("estimation/unknown", json={"config": cfg.__dict__}).status_code == 422
