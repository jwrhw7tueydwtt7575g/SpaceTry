"""Validation matrix smoke test: tiny run proving the report contract (offline)."""
from spaceforge_mvp.eval.validation_matrix import (
    OVERRIDES_THRESHOLD,
    SUCCESS_THRESHOLD,
    run_episodes,
    run_matrix,
)


def test_matrix_report_contract_on_two_episodes():
    report = run_matrix(episodes=2, seed=0, levels=["nominal"])
    assert report["schema_version"] == 1
    assert report["episodes_per_level"] == 2
    assert set(report["levels"]) == {"nominal"}
    nominal = report["levels"]["nominal"]
    assert nominal["episodes"] == 2
    assert 0.0 <= nominal["success_rate"] <= 1.0
    assert nominal["invariant_violations"] == 0
    for key in ("pose_error", "llm_validity", "curriculum", "sim2sim_gap"):
        assert report[key]["status"] in ("measured", "unavailable")
    assert report["thresholds"]["min_success_rate"] == SUCCESS_THRESHOLD
    assert report["thresholds"]["max_avg_overrides"] == OVERRIDES_THRESHOLD
    assert set(report["verdicts"]) == {
        "success_above_threshold", "fuel_within_budget", "no_invariant_violations"}
    assert any("Gazebo" in item for item in report["unverified"])


def test_episode_runner_counts_overrides_and_dv():
    metrics = run_episodes("nominal", episodes=3, seed=1)
    assert metrics["episodes"] == 3
    assert metrics["avg_dv_mps"] >= 0.0
    assert metrics["avg_overrides"] >= 0.0
    assert metrics["successes"] <= 3


def test_controllers_fly_on_the_observed_state():
    from spaceforge_mvp.eval.validation_matrix import _observed_state
    import numpy as np
    obs = np.array([0.5, -0.25, 0.1, 0.05, 0.0, -0.05, 1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    pos, vel = _observed_state(obs)
    np.testing.assert_allclose(pos, [10.0, -5.0, 2.0], atol=1e-5)
    np.testing.assert_allclose(vel, [0.1, 0.0, -0.1], atol=1e-6)
    # Sensor noise reaches the controller: the same starts cost more delta-v with noise.
    clean = run_episodes("nominal", episodes=3, seed=2)
    noisy = run_episodes("randomized", episodes=3, seed=2)
    assert noisy["avg_dv_mps"] > clean["avg_dv_mps"]


def test_ppo_level_runs():
    metrics = run_episodes("faults", episodes=2, seed=3, controller="ppo")
    assert metrics["controller"] == "ppo" and metrics["episodes"] == 2
