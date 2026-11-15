"""Regression tests: the safety gate cannot be switched off by a goal label, and
RL controllers act on the environment's real observation."""

import numpy as np
import pytest

from spaceforge_mvp.config import SafetyConfig
from spaceforge_mvp.safety.mission_safety import evaluate_goal


def test_proximity_gate_is_geometric_by_default():
    # A goal label must never disable collision protection by default.
    for goal in ("INSPECT", "DOCK", "ANYTHING"):
        out = evaluate_goal(goal_type=goal, current_dist=3.0, fuel_remaining=0.5, current_speed=0.5)
        assert out["status"] == "rejected", goal


def test_legacy_label_scoped_gating_is_opt_in():
    legacy = SafetyConfig(enforce_proximity_for_all_goals=False)
    out = evaluate_goal(goal_type="INSPECT", current_dist=3.0, fuel_remaining=0.5,
                        current_speed=0.5, safety_config=legacy)
    assert out["status"] == "accepted"


def test_strict_mode_makes_proximity_purely_geometric():
    strict = SafetyConfig(enforce_proximity_for_all_goals=True)
    out = evaluate_goal(
        goal_type="INSPECT",
        current_dist=3.0,
        fuel_remaining=0.5,
        current_speed=0.5,
        commanded_action=np.array([1.0, 0.0, 0.0]),
        rel_vel=np.array([0.5, 0.0, 0.0]),
        safety_config=strict,
    )
    assert out["status"] == "rejected"


def test_custom_proximity_goals_extend_scope():
    cfg = SafetyConfig(proximity_goals=("APPROACH", "DOCK"), enforce_proximity_for_all_goals=False)
    out = evaluate_goal(
        goal_type="DOCK",
        current_dist=3.0,
        fuel_remaining=0.5,
        current_speed=0.5,
        commanded_action=np.array([1.0, 0.0, 0.0]),
        rel_vel=np.array([0.5, 0.0, 0.0]),
        safety_config=cfg,
    )
    assert out["status"] == "rejected"


def test_safety_config_round_trips_through_runconfig(tmp_path):
    from spaceforge_mvp.config import MissionConfig, RunConfig

    mission = MissionConfig(
        start_pos=(4, 0, 0), target_pos=(0, 0, 0),
        start_vel=(0, 0, 0), target_vel=(0, 0, 0),
        initial_fuel=0.8, duration=2, dt=1.0, mean_motion=0.00113,
        safety_mode="v2",
    )
    cfg = RunConfig(mission=mission, safety=SafetyConfig(enforce_proximity_for_all_goals=False), safety_mode="v2")
    restored = RunConfig.read_json(cfg.write_json(tmp_path / "m.json"))
    assert restored.safety.enforce_proximity_for_all_goals is False
    assert restored.safety.proximity_goals == ("APPROACH",)


def test_observation_controllers_see_the_environment_observation():
    """record_episode hands observation controllers the env's own obs: real time and fuel."""
    from spaceforge_mvp.viz.record import record_episode

    seen = []

    def controller(rel_pos, rel_vel, obs=None):
        seen.append(np.array(obs, dtype=np.float64))
        return np.array([0.5, 0.0, 0.0])

    controller.uses_observation = True
    episode = record_episode(controller, seed=3, initial=([10.0, 0.0, 0.0], [0.0, 0.0, 0.0]), max_steps=5, safety="off")
    frames = episode["frames"]
    assert len(seen) == 5
    for k, obs in enumerate(seen):
        assert obs[7] == pytest.approx(k / 5)                       # elapsed fraction of the episode
        assert obs[6] == pytest.approx(frames[k]["fuel"], abs=1e-6)  # fuel before step k
        assert obs[0] * 20.0 == pytest.approx(frames[k]["pos"][0], abs=1e-5)


def test_rl_controller_requires_the_observation():
    from spaceforge_mvp.viz.record import rl_controller

    act = rl_controller("checkpoints/ppo_spacecraft_final.zip")
    assert act.uses_observation
    with pytest.raises(ValueError):
        act(np.array([10.0, 0.0, 0.0]), np.zeros(3))
    obs = np.zeros(10, dtype=np.float32)
    assert act(None, None, obs=obs).shape == (3,)
