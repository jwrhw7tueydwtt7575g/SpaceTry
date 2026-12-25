"""Gymnasium RL environment over a synchronized ROS/Gazebo transport.

Episodes end the same way as in ``spaceforge_mvp.env.SpacecraftEnv``:

* docked: within ``docking_distance_m`` and slower than ``docking_speed_mps``
  (terminated, +``docking_bonus``)
* collision: the step between two samples passed through the capture sphere at
  or above the docking speed (terminated, -``collision_penalty``)
* out of bounds (> ``work_volume_m``), empty tank, stale sensor or the step
  budget (truncated)

The step reward is the range closed since the previous sample plus the terminal
terms. Collision is judged from consecutive sensor samples, so it works the same
over the mock transport and over Gazebo.
"""
from __future__ import annotations
from typing import Optional
import numpy as np
import gymnasium as gym
from gymnasium import spaces
from spaceforge_mvp.env.spacecraft_env import swept_collision
from .contract import (ACTION_DIM, OBSERVATION_DIM, ANGULAR_RATE_SCALE_RADPS, POSITION_SCALE_M, VELOCITY_SCALE_MPS, ActionLimits, SensorState)
from .transport import MockTransport


class SpacecraftRLEnv(gym.Env):
    """Transport-backed environment; the pure Python backend is the fast default."""
    metadata = {"render_modes": []}

    def __init__(self, backend=None, transport=None, action_limits: Optional[ActionLimits] = None, max_steps: int = 300,
                 sensor_timeout_s: float = 0.25, docking_distance_m: float = 0.5, docking_speed_mps: float = 0.1,
                 work_volume_m: float = 100.0, docking_bonus: float = 100.0, collision_penalty: float = 50.0):
        super().__init__()
        self.limits = action_limits or ActionLimits()
        if transport is None:
            if backend is None:
                from spaceforge_mvp.env.spacecraft_env import SpacecraftEnv
                backend = SpacecraftEnv()
            transport = MockTransport(backend, mass_kg=self.limits.mass_kg)
        self.transport = transport
        self.max_steps = int(max_steps)
        self.sensor_timeout_s = float(sensor_timeout_s)
        self.docking_distance_m = float(docking_distance_m)
        self.docking_speed_mps = float(docking_speed_mps)
        self.work_volume_m = float(work_volume_m)
        self.docking_bonus = float(docking_bonus)
        self.collision_penalty = float(collision_penalty)
        self.observation_space = spaces.Box(-np.inf, np.inf, shape=(OBSERVATION_DIM,), dtype=np.float32)
        self.action_space = spaces.Box(-1.0, 1.0, shape=(ACTION_DIM,), dtype=np.float32)
        self._sample: Optional[SensorState] = None
        self._last_stamp_ns = -1
        self._step_count = 0
        self._previous_distance = 0.0

    @staticmethod
    def observation_contract() -> tuple[str, ...]:
        return ("relative_position_m_normalized[0:3]", "relative_velocity_mps_normalized[3:6]", "target_orientation_xyzw[6:10]", "vehicle_orientation_xyzw[10:14]", "vehicle_angular_velocity_radps_normalized[14:17]", "fuel_fraction[17]")

    def _observe(self, sample: SensorState) -> np.ndarray:
        values = np.concatenate((
            np.asarray(sample.relative_position_m, dtype=np.float64) / POSITION_SCALE_M,
            np.asarray(sample.relative_velocity_mps, dtype=np.float64) / VELOCITY_SCALE_MPS,
            np.asarray(sample.target_orientation_xyzw, dtype=np.float64),
            np.asarray(sample.vehicle_orientation_xyzw, dtype=np.float64),
            np.asarray(sample.vehicle_angular_velocity_radps, dtype=np.float64) / ANGULAR_RATE_SCALE_RADPS,
            np.asarray([sample.fuel_fraction], dtype=np.float64),
        ))
        return values.astype(np.float32)

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self._sample = self.transport.reset_simulator(seed=seed)
        self._last_stamp_ns = self._sample.stamp_ns
        self._step_count = 0
        self._previous_distance = float(np.linalg.norm(self._sample.relative_position_m))
        return self._observe(self._sample), {"sim_time_ns": self._last_stamp_ns, "frame_id": self._sample.frame_id, "child_frame_id": self._sample.child_frame_id, "reset": True}

    def _collided(self, previous: SensorState, sample: SensorState) -> bool:
        dt = (sample.stamp_ns - previous.stamp_ns) / 1e9
        if dt <= 0.0:
            return False
        v0 = np.asarray(previous.relative_velocity_mps, dtype=np.float64)
        v1 = np.asarray(sample.relative_velocity_mps, dtype=np.float64)
        accel = (v1 - v0) / dt
        return swept_collision(previous.relative_position_m, v0, accel, dt,
                               self.docking_distance_m, self.docking_speed_mps)

    def step(self, action):
        if self._sample is None:
            raise RuntimeError("reset() must be called before step()")
        raw = np.asarray(action, dtype=np.float64).reshape(-1)
        if raw.shape != (ACTION_DIM,) or not np.isfinite(raw).all():
            raise ValueError(f"action must have shape ({ACTION_DIM},), got {raw.shape}")
        clipped = np.clip(raw, -1.0, 1.0)
        force = clipped[:3] * np.asarray(self.limits.force_n, dtype=np.float64)
        torque = clipped[3:] * np.asarray(self.limits.torque_nm, dtype=np.float64)
        self.transport.publish_wrench(force, torque, self._last_stamp_ns)
        sample = self.transport.wait_for_sensor(self._last_stamp_ns, self.sensor_timeout_s)
        self._step_count += 1
        clipped_flag = bool(np.any(raw != clipped))
        if sample is None or sample.stamp_ns <= self._last_stamp_ns:
            info = {"termination_reason": "stale_or_missing_sensor", "stale_sensor": True, "sim_time_ns": self._last_stamp_ns, "action_clipped": clipped_flag}
            return self._observe(self._sample), -1.0, False, True, info
        previous = self._sample
        self._sample = sample
        self._last_stamp_ns = sample.stamp_ns
        distance = float(np.linalg.norm(sample.relative_position_m))
        speed = float(np.linalg.norm(sample.relative_velocity_mps))
        reward = float(self._previous_distance - distance)
        self._previous_distance = distance

        success = distance < self.docking_distance_m and speed < self.docking_speed_mps
        collision = not success and self._collided(previous, sample)
        reason = None
        terminated = truncated = False
        if success:
            terminated, reason = True, "docking_success"
            reward += self.docking_bonus
        elif collision:
            terminated, reason = True, "collision"
            reward -= self.collision_penalty
        elif distance > self.work_volume_m:
            truncated, reason = True, "out_of_bounds"
        elif sample.fuel_fraction <= 0.0:
            truncated, reason = True, "fuel"
        elif self._step_count >= self.max_steps:
            truncated, reason = True, "episode_timeout"
        info = {"sim_time_ns": sample.stamp_ns, "stale_sensor": False, "distance_m": distance, "speed_mps": speed,
                "is_success": success, "collision": collision, "action_clipped": clipped_flag,
                "force_n": force, "torque_nm": torque}
        if reason is not None:
            info["termination_reason"] = reason
        return self._observe(sample), reward, terminated, truncated, info

    def close(self):
        close = getattr(self.transport, "close", None)
        if close is not None:
            close()
