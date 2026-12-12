import numpy as np
import pytest
from spaceforge_rl_env.classical import prove_stage1_approach
from spaceforge_rl_env.contract import ACTION_DIM, OBSERVATION_DIM
from spaceforge_rl_env.env import SpacecraftRLEnv

def test_contract_is_frozen_and_normalized():
    env = SpacecraftRLEnv()
    assert env.observation_space.shape == (18,)
    assert env.action_space.shape == (6,)
    obs, info = env.reset(seed=4)
    assert obs.shape == (OBSERVATION_DIM,)
    assert np.all(np.isfinite(obs))
    assert ACTION_DIM == 6
    assert env.observation_contract()[0].startswith("relative_position")
    assert info["sim_time_ns"] == 0

def test_mock_transport_command_flow_and_timestamps():
    env = SpacecraftRLEnv()
    env.reset(seed=1)
    obs, reward, terminated, truncated, info = env.step(np.asarray([1, 0, 0, 0, 0, 0], dtype=np.float32))
    assert info["sim_time_ns"] > 0
    assert not info["stale_sensor"]
    # A unit action is the default force limit (0.1 N, the simulator's authority on 1 kg).
    assert env.transport.published_commands[-1][1][0] == pytest.approx(0.1)
    assert obs.shape == (18,)
    assert not terminated and not truncated

def test_action_limits_and_timeout():
    env = SpacecraftRLEnv(max_steps=1)
    env.reset(seed=2)
    _, _, _, truncated, info = env.step(np.full(6, 3.0, dtype=np.float32))
    assert truncated and info["action_clipped"]

def test_stage1_classical_controller_completes():
    result = prove_stage1_approach()
    assert result.success
    assert result.distance_m < 0.5
    assert result.speed_mps < 0.1


def _backend(start=(10.0, 0.0, 0.0), accel=0.1, duration=60.0):
    from spaceforge_mvp.config import ActuatorConfig, MissionConfig, PhysicsConfig, RunConfig
    from spaceforge_mvp.env.spacecraft_env import SpacecraftEnv
    mission = MissionConfig(start, (0, 0, 0), (0, 0, 0), (0, 0, 0), 1.0, duration, 1.0, 0.00113, "off")
    return SpacecraftEnv(run_config=RunConfig(mission=mission, physics=PhysicsConfig(n=0.00113, dt=1.0),
                                              actuator=ActuatorConfig(max_cmd_accel=accel)))


@pytest.mark.parametrize("accel,force,expected_dv", [(1.0, 1.0, 1.0), (0.1, 0.05, 0.05), (0.1, 1.0, 0.1)])
def test_wrench_units_are_physical(accel, force, expected_dv):
    """F/m for one second changes the velocity by F/m, saturating at the backend authority."""
    from spaceforge_rl_env.contract import ActionLimits
    backend = _backend(accel=accel)
    env = SpacecraftRLEnv(backend=backend, action_limits=ActionLimits(force_n=(force, 1.0, 1.0)))
    env.reset(seed=0)
    env.step(np.array([1.0, 0, 0, 0, 0, 0]))
    assert backend.rel_vel[0] == pytest.approx(expected_dv, rel=1e-3)


def test_flying_through_the_target_terminates_as_a_collision():
    backend = _backend(start=(3.0, 0.0, 0.0))
    env = SpacecraftRLEnv(backend=backend, max_steps=60)
    env.reset(seed=0)
    for step in range(60):
        _, reward, terminated, truncated, info = env.step(np.array([-1.0, 0, 0, 0, 0, 0]))
        if terminated or truncated:
            break
    assert terminated and info["termination_reason"] == "collision" and info["collision"]
    assert reward < -10.0
    assert float(np.linalg.norm(backend.rel_pos)) < 3.0  # stopped at the crossing, not flown on


def test_leaving_the_work_volume_truncates():
    backend = _backend(start=(95.0, 0.0, 0.0), duration=300.0)
    env = SpacecraftRLEnv(backend=backend, max_steps=300)
    env.reset(seed=0)
    for _ in range(300):
        _, _, terminated, truncated, info = env.step(np.array([1.0, 0, 0, 0, 0, 0]))
        if terminated or truncated:
            break
    assert truncated and info["termination_reason"] == "out_of_bounds"


def test_guidance_node_requests_the_glideslope_in_newtons():
    from spaceforge_mvp.control.glideslope import glideslope_action
    from spaceforge_rl_env.guidance_node import wrench_for_state
    pos, vel = (12.0, -7.0, 3.5), (0.0, 0.0, 0.0)
    np.testing.assert_allclose(wrench_for_state(pos, vel), glideslope_action(np.array(pos), np.array(vel)) * 0.1)
