"""Gymnasium environment for a single generated mission.

The environment follows the MissionSpec and MissionScene exactly: the physics
comes from ``MissionSim``, asteroid fields / debris are the scene's particles,
and reward shaping rewards progress toward the mission goal while charging for
fuel, damage and failure.  All terminal outcomes carry a plain failure reason.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from .bodies import BodySpec
from .params import MissionSpec
from .physics import MissionSim, orbit_achieved, wrap_pi
from .scene import MissionScene, ROCKET_RADIUS_M, build_scene

OUTCOME_LABELS = {
    "docked": "Docked with the station",
    "station_collision": "Reached the port too fast",
    "orbit_achieved": "Reached orbit",
    "landed": "Landed safely",
    "crashed": "Crashed",
    "crash_landing": "Crashed on landing",
    "missed_pad": "Missed the landing pad",
    "fuel_out": "Ran out of fuel",
    "engine_failure": "Lost control after engine failure",
    "asteroid_collision": "Hit an asteroid",
    "debris_hit": "Destroyed by debris",
    "solar_storm": "Lost to the solar storm",
    "timeout": "Ran out of time",
    "escaped": "Flew off course",
}


def _approach(p0, p1, q0, q1):
    d0 = p0 - q0
    d1 = p1 - q1
    seg = d1 - d0
    denom = float(np.dot(seg, seg))
    if denom < 1e-12:
        return float(np.linalg.norm(d0)), 0.0, denom
    s = max(0.0, min(1.0, -float(np.dot(d0, seg)) / denom))
    return float(np.linalg.norm(d0 + s * seg)), s, denom


def _min_distance_on_step(p0, p1, q0, q1) -> float:
    return _approach(p0, p1, q0, q1)[0]


class MissionEnv(gym.Env):
    """One isolated rocket mission with continuous thrust/tilt control."""

    metadata = {"render_modes": []}

    OBS_DIM = 18

    def __init__(
        self,
        spec: Optional[MissionSpec] = None,
        scene: Optional[MissionScene] = None,
        seed: Optional[int] = None,
    ) -> None:
        super().__init__()
        if scene is None:
            if spec is None:
                spec = MissionSpec()
            scene = build_scene(spec)
        self.scene = scene
        self.spec = scene.spec
        self.body: BodySpec = scene.body
        self.kind = scene.kind
        self.dt = scene.dt_sim
        self.max_steps = scene.max_steps
        self.time_limit = scene.time_limit_s
        self.hazard_schedule = scene.hazard_schedule
        self.diff_factor = float(self.hazard_schedule.get("difficulty_factor", 1.0))

        self.observation_space = spaces.Box(
            low=-np.inf, high=np.inf, shape=(self.OBS_DIM,), dtype=np.float32
        )
        self.action_space = spaces.Box(low=-1.0, high=1.0, shape=(2,), dtype=np.float32)

        if self.kind == "landing":
            self.alt_scale = max(scene.start_altitude_m, 1.0)
            self.v_scale = max(40.0, 2.2 * self.body.default_descent_mps)
        else:
            self.alt_scale = max(scene.target_altitude_m, 1.0)
            self.v_scale = max(self.body.circular_speed(scene.target_altitude_m), 1.0)
        self._prev_phi: float = 0.0
        self._event_cursor = 0
        self._step_count = 0
        self._active_particles: List[int] = []
        self._last_staging_time = -999.0
        self._done = False
        self._outcome: Optional[str] = None
        self._episode_reward = 0.0
        self._last_events: List[Dict[str, Any]] = []
        self.sim = MissionSim(self.spec, self.body)
        self._reset_state(seed)

    # ---------------------------------------------------------------- helpers
    def _reset_state(self, seed: Optional[int]) -> None:
        super().reset(seed=seed)
        self.sim = MissionSim(self.spec, self.body)
        self._active_particles = list(range(len(self.scene.asteroids)))
        self.encounters = {}
        self._event_cursor = 0
        self._step_count = 0
        self._last_staging_time = -999.0
        self._done = False
        self._outcome = None
        self._episode_reward = 0.0
        self._last_events = []
        self._prev_phi = self._potential()
        self._start_pos = self.sim.pos.copy()

    @property
    def initial_fuel_kg(self) -> float:
        return max(1e-6, sum(self.sim.initial_fuel))

    def _potential(self) -> float:
        sim = self.sim
        if self.kind == "docking":
            distance = math.hypot(*(sim.pos - sim.port))
            excess = max(0., math.hypot(*sim.vel) - min(.5, .05 + .03 * distance))
            return -distance / 20. - 2. * excess
        body = self.body
        r = max(float(np.linalg.norm(sim.pos)), 1.0)
        alt = max(0.0, r - body.radius_m)
        v_r, v_t = sim.local_components()
        if self.kind == "landing":
            angle = math.atan2(sim.pos[1], sim.pos[0])
            pad_arc = abs(wrap_pi(angle - math.pi / 2.0)) * body.radius_m
            speed = float(np.linalg.norm(sim.vel))
            phi = (
                -0.85 * alt / max(self.alt_scale, 1.0)
                - 0.55 * pad_arc / max(self.scene.pad_radius_m * 4.0, 3_000.0)
                - 0.15 * speed / max(2.0 * body.default_descent_mps + 50.0, 1.0)
                - 0.10 * abs(sim.tilt) / math.pi
            )
            return float(phi)
        target = max(self.scene.target_altitude_m, 1.0)
        v_circ_ref = body.circular_speed(target) * math.sqrt(1+self.spec.target_eccentricity)
        phi = (
            -abs(alt - target) / target
            - 1.5 * abs(v_t - v_circ_ref) / v_circ_ref
            - 0.5 * abs(v_r) / v_circ_ref
        )
        return float(phi)

    def _engine_efficiency_ratio(self) -> float:
        base = max(1e-6, float(self.spec.mods.thrust_mult))
        return float(self.sim.engine_efficiency() / base)

    def _get_obs(self) -> np.ndarray:
        sim = self.sim
        body = self.body
        r = max(float(np.linalg.norm(sim.pos)), 1.0)
        alt = r - body.radius_m
        v_r, v_t = sim.local_components()
        angle = math.atan2(sim.pos[1], sim.pos[0])
        if self.kind == "landing":
            angle_offset = wrap_pi(angle - math.pi / 2.0)
            pad_norm = angle_offset * body.radius_m / max(self.scene.pad_radius_m, 1.0)
            target_ratio = 0.0
            alt_goal = -alt / self.alt_scale
        else:
            pad_norm = 0.0
            target_ratio = 1.0
            alt_goal = (self.scene.target_altitude_m - alt) / self.alt_scale
        stage = sim.active_stage
        max_accel = 0.0
        if stage is not None:
            max_accel = sim.engine_efficiency() * stage.thrust_n / max(sim.mass_kg, 1.0)
        obs = np.array(
            [
                float(np.clip(alt / self.alt_scale, -0.5, 3.0)),
                float(np.clip(v_r / (self.v_scale * 0.2), -5.0, 5.0)),
                float(np.clip(v_t / self.v_scale, -2.0, 2.0)),
                target_ratio,
                float(np.clip(alt_goal, -2.0, 3.0)),
                math.sin(sim.tilt),
                math.cos(sim.tilt),
                float(np.clip(sim.omega / 1.9, -2.0, 2.0)),
                float(sim.fuel_fraction),
                float(np.clip(sim.time / max(self.time_limit, 1.0), 0.0, 1.2)),
                float(sim.health),
                self._engine_efficiency_ratio(),
                float(np.clip(pad_norm, -5.0, 5.0)),
                float((sim.stage + 1) / max(1, sim.rocket.stage_count)),
                1.0 if sim.storm_active else 0.0,
                1.0 if sim.wind_active else 0.0,
                float(np.clip(max_accel / 20.0, 0.0, 2.5)),
                float(np.clip(self.body.mu_m3_s2 / (r * r) / 10.0, 0.0, 3.0)),
            ],
            dtype=np.float64,
        )
        if self.kind == "docking":
            obs[:2] = (sim.pos - sim.port) / 20.
            obs[2:4] = sim.vel
        # sensor-failure and storm noise (better sensors cut it in half)
        noise_scale = 0.5 if self.spec.mods.better_sensors else 1.0
        noise = 0.0
        if sim.sensor_failed:
            noise += 0.07 * noise_scale
        if sim.storm_active:
            noise += 0.035 * noise_scale
        if noise > 0.0:
            for index in ((0, 1, 2, 3) if self.kind == "docking" else (0, 1, 2, 4, 12)):
                obs[index] += float(self.np_random.normal(0.0, noise))
        return obs.astype(np.float32)

    # -------------------------------------------------------------------- gym
    def reset(
        self,
        *,
        seed: Optional[int] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, Dict[str, Any]]:
        self._reset_state(seed)
        info = {
            "episode_reward": 0.0,
            "outcome": None,
            "success": False,
            "telemetry": self.sim.telemetry(),
        }
        return self._get_obs(), info

    def _fail(self, code: str) -> Tuple[bool, str]:
        self._done = True
        self._outcome = code
        return True, code

    def step(self, action: np.ndarray) -> Tuple[np.ndarray, float, bool, bool, Dict[str, Any]]:
        if self._done:
            raise RuntimeError("episode already finished; call reset()")
        act = np.asarray(action, dtype=np.float64).reshape(2)
        if not np.isfinite(act).all():
            raise ValueError("Actions must be finite")
        act = np.clip(act, -1.0, 1.0)
        throttle = float((act[0] + 1.0) / 2.0)
        desired_tilt = float(act[1] * math.pi)

        sim = self.sim
        prev_phi = self._prev_phi
        prev_health = sim.health
        prev_fuel_total = sum(sim.fuel)
        t_prev = sim.time
        pos_prev = sim.pos.copy()

        sim.step(throttle, desired_tilt, dt=self.dt)
        if self.kind == "docking":
            throttle = sim.throttle
        self._step_count += 1

        # --- particle collisions (swept over the step) ---
        t_new = sim.time
        pos_new = sim.pos.copy()
        new_events: List[Dict[str, Any]] = []
        if sim.contact is None and sim.destroyed_cause is None:
            hit_indices: List[int] = []
            for idx in self._active_particles:
                particle = self.scene.asteroids[idx]
                if particle.kind == "debris" and not sim._active("debris", True):
                    continue
                q_prev = particle.position(t_prev)
                q_new = particle.position(t_new)
                combined_radius = particle.radius_m + ROCKET_RADIUS_M
                distance, fraction, travel2 = _approach(pos_prev, pos_new, q_prev, q_new)
                prior = self.encounters.get(idx)
                if prior is None or distance < prior["distance_m"]:
                    self.encounters[idx] = dict(
                        object_id=particle.id, kind=particle.kind, distance_m=distance,
                        clearance_m=distance-combined_radius, combined_radius_m=combined_radius,
                        tca_s=t_prev+fraction*(t_new-t_prev),
                        relative_speed_mps=math.sqrt(travel2)/(t_new-t_prev) if t_new>t_prev else None,
                        impact=distance<=combined_radius,
                    )
                if distance <= combined_radius:
                    hit_indices.append(idx)
            for idx in hit_indices:
                particle = self.scene.asteroids[idx]
                self._active_particles.remove(idx)
                damage = particle.base_damage * self.diff_factor
                cause = "debris_hit" if particle.kind == "debris" else "asteroid_collision"
                health_before = sim.health
                sim.apply_damage(damage, cause)
                lost = health_before - sim.health
                # small momentum kick and tumble from the impact
                pvel = np.array(particle.vel, dtype=np.float64)
                speed = float(np.linalg.norm(pvel))
                if speed > 1e-6:
                    kick = min(25.0, 2.0 + 0.05 * particle.radius_m + 0.02 * speed) * (particle.base_damage * self.diff_factor)
                    sim.vel = sim.vel + (pvel / speed) * kick
                    sim.omega = max(-1.9, min(1.9, sim.omega + (0.25 if particle.kind == "asteroid" else 0.06)))
                label = "Debris impact" if particle.kind == "debris" else "Asteroid impact"
                ev = {
                    "particle": particle.id,
                    "encounter": self.encounters[idx],
                    "t": round(t_new, 2),
                    "type": cause,
                    "label": label,
                    "detail": f"-{int(round(lost * 100))}% hull",
                }
                sim.events.append(ev)
                new_events.append(ev)

        # --- new simulation events since last step ---
        all_new_events = sim.events[self._event_cursor :]
        self._event_cursor = len(sim.events)
        for ev in all_new_events:
            if ev.get("type") == "staging":
                self._last_staging_time = float(ev.get("t", t_new))
        self._last_events = all_new_events

        # --- potential / shaping reward ---
        phi = self._potential()
        progress = 50.0 * (phi - prev_phi)
        self._prev_phi = phi
        fuel_burned = max(0.0, prev_fuel_total - sum(sim.fuel)) / self.initial_fuel_kg
        fuel_pen = -2.0 * fuel_burned
        effort_pen = -0.008 * (throttle * throttle) - 0.004 * (float(act[1]) * float(act[1]))
        damage_pen = -0.8 * max(0.0, prev_health - sim.health)
        time_pen = -0.008
        reward = progress + fuel_pen + effort_pen + damage_pen + time_pen
        reward_components = {
            "progress": progress,
            "fuel": fuel_pen,
            "effort": effort_pen,
            "damage": damage_pen,
            "time": time_pen,
            "terminal": 0.0,
        }

        # --- terminate checks ---
        terminated = False
        truncated = False
        outcome: Optional[str] = None
        success = False

        if sim.destroyed_cause is not None:
            terminated = True
            outcome = sim.destroyed_cause
        elif sim.docking_outcome:
            terminated = True
            outcome = sim.docking_outcome
            success = outcome == "docked"
        elif sim.contact is not None:
            terminated = True
            contact = sim.contact
            if self.kind == "landing":
                limits = self.scene.landing_limits
                ok = (
                    abs(contact.radial_speed) <= limits["max_touch_speed_mps"]
                    and abs(contact.tangential_speed) <= limits["max_tangential_speed_mps"]
                    and abs(contact.tilt_deg) <= limits["max_tilt_deg"]
                    and contact.pad_offset_m <= limits["pad_radius_m"]
                )
                if ok:
                    success = True
                    outcome = "landed"
                elif contact.pad_offset_m > limits["pad_radius_m"] and abs(contact.radial_speed) <= limits["max_touch_speed_mps"]:
                    outcome = "missed_pad"
                else:
                    outcome = "crash_landing"
            else:
                outcome = "engine_failure" if self._recent_engine_failure() else "crashed"
        elif orbit_achieved(sim):
            terminated = True
            success = True
            outcome = "orbit_achieved"
        elif sum(sim.fuel) <= 1e-6:
            terminated = True
            outcome = "fuel_out"
        elif sim.escaped:
            terminated = True
            outcome = "escaped"
        elif self._step_count >= self.max_steps or sim.time >= self.time_limit - 1e-9:
            truncated = True
            outcome = "timeout"

        if terminated or truncated:
            if success:
                terminal_reward = 150.0 * (0.6 + 0.4 * sim.health)
            else:
                terminal_reward = {
                    "crashed": -90.0,
                    "station_collision": -110.0,
                    "crash_landing": -90.0,
                    "missed_pad": -80.0,
                    "fuel_out": -70.0,
                    "engine_failure": -90.0,
                    "asteroid_collision": -110.0,
                    "debris_hit": -110.0,
                    "solar_storm": -100.0,
                    "escaped": -90.0,
                    "timeout": -55.0,
                }.get(outcome or "", -70.0)
            reward += terminal_reward
            reward_components["terminal"] = terminal_reward
            self._done = True
            self._outcome = outcome
        self._episode_reward += reward

        telemetry = sim.telemetry()
        telemetry["phase"] = self._phase_label()
        info = {
            "success": bool(success),
            "outcome": outcome if (terminated or truncated) else None,
            "failure_reason": None if success else (outcome if (terminated or truncated) else None),
            "outcome_label": OUTCOME_LABELS.get(outcome or "", ""),
            "reward": float(reward),
            "episode_reward": float(self._episode_reward),
            "reward_components": reward_components,
            "episode_step": int(self._step_count),
            "events": all_new_events,
            "telemetry": telemetry,
            "orbit": sim.orbital_elements() if self.kind in ("launch", "transfer") else None,
        }
        return self._get_obs(), float(reward), bool(terminated), bool(truncated), info

    def screening(self):
        """Summarize full-resolution checks before frame decimation."""
        rows = sorted(self.encounters.values(), key=lambda x: (x["clearance_m"], x["object_id"]))
        impacts = sum(x["impact"] for x in rows)
        generated = len(self.scene.asteroids)
        return dict(
            generated=generated, screened=len(rows), impacts=impacts, closest=rows[:10],
            status=("NOT APPLICABLE" if not generated else "IMPACT" if impacts else
                    "INCOMPLETE" if len(rows)<generated else "NO IMPACT OBSERVED"),
            method="Minimum separation along each relative step segment during active collision checks. Clearance subtracts both model radii. Speed is the step average.",
            boundary="Synthetic 2D obstacles with constant velocity. Damage is heuristic. No catalog tracking, covariance or collision probability.",
        )

    def _recent_engine_failure(self) -> bool:
        return any(item["type"] == "engine_failure" and item["start_s"] <= self.sim.time < item["end_s"] + 20
                   for item in self.hazard_schedule["timeline"])

    def _phase_label(self) -> str:
        sim = self.sim
        if sim.engine_failed:
            return "Engine failure"
        if self.kind == "docking":
            if sim.docking_outcome:
                return OUTCOME_LABELS[sim.docking_outcome]
            return "Final approach" if math.hypot(*(sim.pos - sim.port)) <= 5 else "Rendezvous"
        if self.kind == "landing":
            alt = sim.altitude_m
            if sim.contact is not None:
                return "Touchdown"
            if alt > 0.55 * self.scene.start_altitude_m:
                return "Descent"
            if alt > 120.0:
                return "Braking burn"
            return "Final descent"
        if sim.on_pad or (sim.altitude_m < 400.0 and sim.time < 12.0):
            return "Liftoff"
        if orbit_achieved(sim):
            return "Orbit achieved"
        if self.kind == "transfer":
            return "Orbit insertion" if sim.throttle > 0.05 else "Approach"
        if sim.time - self._last_staging_time <= 3.0:
            return "Staging"
        if sim.throttle < 0.05 and sim.altitude_m > 0.25 * self.scene.target_altitude_m:
            return "Coasting"
        return "Ascent"

    # ------------------------------------------------------------- replay aid
    def frame(self) -> Dict[str, Any]:
        sim = self.sim
        tel = sim.telemetry()
        return {
            "t": round(sim.time, 2),
            "pos": [round(float(x), 4 if self.kind == "docking" else 1) for x in sim.pos],
            "range_m": round(math.hypot(*(sim.pos - sim.port)), 4) if self.kind == "docking" else None,
            "tanks": [round(f / max(i, 1e-9), 5) for f, i in zip(sim.fuel, sim.initial_fuel)],
            "vel": [round(float(sim.vel[0]), 2), round(float(sim.vel[1]), 2)],
            "tilt": round(math.degrees(sim.tilt), 1),
            "fuel": round(sim.fuel_fraction, 4),
            "health": round(sim.health, 3),
            "throttle": round(sim.throttle, 3),
            "thrust": round(sim.thrust_n, 0),
            "stage": sim.stage + 1,
            "mass": round(sim.mass_kg, 0),
            "alt": round(tel["altitude_m"], 0),
            "speed": round(tel["speed_mps"], 4 if self.kind == "docking" else 1),
            "vr": round(tel["radial_speed_mps"], 1),
            "vt": round(tel["tangential_speed_mps"], 1),
            "flags": [
                1 if sim.engine_failed else 0,
                1 if sim.storm_active else 0,
                1 if sim.sensor_failed else 0,
                1 if sim.wind_active else 0,
                1 if getattr(sim, "leaking", False) else 0,
            ],
            "phase": self._phase_label(),
        }

    @property
    def outcome(self) -> Optional[str]:
        return self._outcome

    @property
    def episode_reward(self) -> float:
        return self._episode_reward

    def render(self):  # pragma: no cover - visualisation is in the browser
        return None
