"""Flight policies and the policy-search learning algorithm.

Instead of hand-coding a guidance law per mission, the agent's policy is a
small parameter vector that the trainer *learns by trial and error* with a
population-based policy search (Cross-Entropy Method).  Each episode evaluates
one candidate; the best candidates are kept and the search distribution moves
toward them.  The resulting parameters are saved as the trained model and can
be replayed deterministically.

All guidance laws work only from the environment observation plus the fixed
mission constants (body, rocket, goal).  The physical simulation, attitude
dynamics, fuel burn and hazards always come from ``MissionSim``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .env import MissionEnv
from .docking import guidance
from .physics import clamp_float
from .scene import MissionScene


@dataclass(frozen=True)
class PolicySpace:
    kind: str
    names: Tuple[str, ...]
    lows: Tuple[float, ...]
    highs: Tuple[float, ...]
    mean0: Tuple[float, ...]

    def size(self) -> int:
        return len(self.names)

    def bounds(self) -> Tuple[np.ndarray, np.ndarray]:
        return np.asarray(self.lows, dtype=np.float64), np.asarray(self.highs, dtype=np.float64)

    def initial_mean(self) -> np.ndarray:
        return np.asarray(self.mean0, dtype=np.float64)

    def initial_sigma(self) -> np.ndarray:
        lo, hi = self.bounds()
        return 0.16 * (hi - lo)

    def clip(self, params: np.ndarray) -> np.ndarray:
        lo, hi = self.bounds()
        return np.minimum(hi, np.maximum(lo, params))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "names": list(self.names),
            "lows": list(self.lows),
            "highs": list(self.highs),
            "mean0": list(self.mean0),
        }


POLICY_SPACES: Dict[str, PolicySpace] = {
    "docking": PolicySpace(
        kind="docking",
        names=("cruise", "glide_time", "gain", "lateral"),
        lows=(.14, 2., .12, .4), highs=(1.2, 20., 1.1, 1.6),
        mean0=(.65, 7., .55, 1.),
    ),
    "launch": PolicySpace(
        kind="launch",
        names=(
            "tau",
            "vrmax",
            "pitch_alt",
            "pitch_pow",
            "kr",
            "kt",
            "turn_alt",
            "turn_pow",
            "vertical_alt",
        ),
        lows=(80.0, 40.0, 30_000.0, 0.4, 0.15, 0.03, 10_000.0, 0.5, 100.0),
        highs=(600.0, 300.0, 350_000.0, 2.0, 1.5, 0.4, 150_000.0, 2.2, 2_000.0),
        mean0=(300.0, 130.0, 90_000.0, 1.3, 0.3, 0.08, 90_000.0, 1.0, 800.0),
    ),
    "transfer": PolicySpace(
        kind="transfer",
        names=("tau", "vrmax", "kr", "kt", "throttle_gain"),
        lows=(50.0, 15.0, 0.2, 0.04, 0.4),
        highs=(400.0, 260.0, 1.5, 0.7, 1.5),
        mean0=(170.0, 140.0, 0.8, 0.3, 0.9),
    ),
    "landing": PolicySpace(
        kind="landing",
        names=(
            "descent_cap",
            "brake_frac",
            "h_gain",
            "tilt_limit",
            "kv",
            "v_final",
            "low_alt",
            "throttle_gain",
            "h_track",
        ),
        lows=(0.6, 0.15, 0.05, 0.25, 0.2, 0.8, 80.0, 0.6, 0.1),
        highs=(3.5, 0.85, 0.7, 1.2, 1.6, 5.0, 700.0, 1.5, 1.0),
        mean0=(1.2, 0.35, 0.18, 0.5, 0.5, 2.5, 250.0, 0.85, 0.25),
    ),
}


class FlightPolicy:
    """Parameterised guidance law → environment action [throttle_norm, tilt_norm]."""

    def __init__(self, scene: MissionScene, params: Sequence[float], policy_kind: Optional[str] = None):
        self.scene = scene
        self.kind = policy_kind or scene.kind
        self.space = POLICY_SPACES[self.kind]
        self.params = self.space.clip(np.asarray(params, dtype=np.float64))
        self.p = {name: float(self.params[i]) for i, name in enumerate(self.space.names)}
        self.body = scene.body
        self.body_radius = scene.body.radius_m
        self.mu = scene.body.mu_m3_s2
        self.alt_scale = max(
            scene.start_altitude_m if scene.kind == "landing" else scene.target_altitude_m, 1.0
        )
        self.v_scale = max(
            (max(40.0, 2.2 * scene.body.default_descent_mps) if scene.kind == "landing"
             else scene.body.circular_speed(scene.target_altitude_m)),
            1.0,
        )
        self.target_alt = scene.target_altitude_m
        self.pad_radius = scene.pad_radius_m

    # ------------------------------------------------------------------ decode
    def _decode(self, obs: np.ndarray) -> Dict[str, float]:
        o = np.asarray(obs, dtype=np.float64)
        alt = float(o[0]) * self.alt_scale
        v_r = float(o[1]) * self.v_scale * 0.2
        v_t = float(o[2]) * self.v_scale
        r = max(self.body_radius + alt, 1.0)
        g = self.mu / (r * r)
        vc = math.sqrt(self.mu * (1+self.scene.spec.target_eccentricity) / r)
        max_accel = float(o[16]) * 20.0
        pad_norm = float(o[12])
        return {
            "alt": alt,
            "v_r": v_r,
            "v_t": v_t,
            "r": r,
            "g": g,
            "vc": vc,
            "max_accel": max_accel,
            "fuel": float(o[8]),
            "time": float(o[9]),
            "health": float(o[10]),
            "engine_ratio": float(o[11]),
            "pad_norm": pad_norm,
            "stage_frac": float(o[13]),
            "storm": float(o[14]),
            "wind": float(o[15]),
        }

    # --------------------------------------------------------------------- act
    def act(self, obs: np.ndarray) -> np.ndarray:
        if self.kind == "docking":
            return guidance(obs[:2].astype(float) * 20., obs[2:4].astype(float), **self.p)
        state = self._decode(obs)
        if self.kind == "launch":
            throttle, tilt = self._launch_action(state)
        elif self.kind == "transfer":
            throttle, tilt = self._transfer_action(state)
        else:
            throttle, tilt = self._landing_action(state)
        throttle = clamp_float(throttle, 0.0, 1.0)
        tilt = clamp_float(tilt, -math.pi, math.pi)
        return np.array([2.0 * throttle - 1.0, tilt / math.pi], dtype=np.float64)

    def _launch_action(self, s: Dict[str, float]) -> Tuple[float, float]:
        p = self.p
        alt, v_r, v_t, r, g, vc = s["alt"], s["v_r"], s["v_t"], s["r"], s["g"], s["vc"]
        if alt < 100.0 and v_r < 1.0:
            return 1.0, 0.0
        target_alt = max(self.target_alt, 60_000.0)
        alt_pos = max(0.0, alt)
        target_vr = clamp_float((target_alt - alt) / p["tau"], -80.0, p["vrmax"])
        target_vt = vc * min(1.0, max(0.0, alt_pos / p["pitch_alt"]) ** p["pitch_pow"])
        ar = p["kr"] * (target_vr - v_r) - v_t * v_t / r + g
        at = p["kt"] * (target_vt - v_t) + v_r * v_t / r
        tilt = math.atan2(at, ar)
        max_tilt = min(math.pi / 2.0, max(0.03, (alt_pos / p["turn_alt"]) ** p["turn_pow"]) * (math.pi / 2.0))
        if alt < p["vertical_alt"]:
            max_tilt = min(max_tilt, 0.05)
        tilt = clamp_float(tilt, -0.3, max_tilt)
        throttle = 1.0
        if s["fuel"] <= 0.0005 or s["max_accel"] <= 0.05:
            throttle = 0.0
        last_stage = s["stage_frac"] >= 0.999
        if last_stage and alt > 0.9 * target_alt and v_t > 0.97 * vc:
            throttle, tilt = 0.0, 0.0
        return throttle, tilt

    def _transfer_action(self, s: Dict[str, float]) -> Tuple[float, float]:
        p = self.p
        alt, v_r, v_t, r, g, vc, max_accel = s["alt"], s["v_r"], s["v_t"], s["r"], s["g"], s["vc"], s["max_accel"]
        target_alt = max(self.target_alt, 30_000.0)
        target_vr = clamp_float((target_alt - alt) / p["tau"], -p["vrmax"], p["vrmax"])
        ar = p["kr"] * (target_vr - v_r) - v_t * v_t / r + g
        at = p["kt"] * (vc - v_t) + v_r * v_t / r
        tilt = math.atan2(at, ar)
        if max_accel <= 0.05 or s["fuel"] <= 0.0005:
            return 0.0, 0.0
        needed = math.hypot(ar, at)
        throttle = clamp_float(needed / max(max_accel, 1e-6) * p["throttle_gain"], 0.0, 1.0)
        return throttle, tilt

    def _landing_action(self, s: Dict[str, float]) -> Tuple[float, float]:
        p = self.p
        alt, v_r, v_t, r, g, max_accel = s["alt"], s["v_r"], s["v_t"], s["r"], s["g"], s["max_accel"]
        pad_norm = s["pad_norm"]
        net_up = max(0.8, max_accel - g)
        target_v_t = clamp_float(p["h_gain"] * pad_norm * self.pad_radius, -120.0, 120.0)
        if alt > p["low_alt"]:
            freefall = math.sqrt(2.0 * p["brake_frac"] * net_up * max(alt - 80.0, 0.0)) + 1.0
            target_v_r = -min(p["descent_cap"] * self.body.default_descent_mps, freefall)
        else:
            target_v_r = -clamp_float(p["v_final"] + 0.012 * alt, p["v_final"], max(p["v_final"], 8.0))
        desired_dvr = clamp_float(p["kv"] * (target_v_r - v_r), -min(0.75 * g, 6.0), 25.0)
        a_r = desired_dvr + g - (v_t * v_t) / r
        a_t = p["h_track"] * (target_v_t - v_t) + (v_r * v_t) / r
        tilt = clamp_float(
            math.atan2(a_t, max(a_r, 0.4 * abs(a_t) + 0.5)),
            -p["tilt_limit"],
            p["tilt_limit"],
        )
        if max_accel <= 0.05 or s["fuel"] <= 0.0005:
            return 0.0, 0.0
        needed = math.hypot(max(a_r, 0.0), a_t)
        throttle = clamp_float(needed / max(max_accel, 0.1) * p["throttle_gain"], 0.0, 1.0)
        if a_r <= 0.0:
            throttle = 0.0
        if alt < 250.0 and v_r < target_v_r - 0.5:
            throttle = max(throttle, 0.75)
        return throttle, tilt

    # ------------------------------------------------------------ persistence
    def to_model(self) -> Dict[str, Any]:
        return {
            "format": "spaceforge-flight-policy-v1",
            "kind": self.kind,
            "names": list(self.space.names),
            "params": [float(v) for v in self.params],
        }

    @classmethod
    def from_model(cls, scene: MissionScene, model: Mapping[str, Any]) -> "FlightPolicy":
        params = [float(v) for v in model.get("params", [])]
        return cls(scene, params, policy_kind=model.get("kind"))


def policy_space_for_scene(scene: MissionScene) -> PolicySpace:
    return POLICY_SPACES[scene.kind]


def run_policy_episode(scene: MissionScene, policy: FlightPolicy, seed: Optional[int] = None,
                       record_frames: bool = True, cancelled=None) -> Dict[str, Any]:
    """Deterministically fly one episode with a policy and return its trace."""
    env = MissionEnv(scene=scene)
    obs, _ = env.reset(seed=seed)
    frames: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    if record_frames:
        frames.append(env.frame())
    total_reward = 0.0
    steps = 0
    while True:
        if cancelled is not None and steps % 8 == 0 and cancelled():
            raise InterruptedError
        action = policy.act(obs)
        obs, reward, terminated, truncated, info = env.step(action)
        total_reward += reward
        steps += 1
        for ev in info.get("events") or []:
            events.append(ev)
        if record_frames:
            frames.append(env.frame())
        if terminated or truncated:
            break
    result = {
        "screening": env.screening(),
        "success": bool(info.get("success", False)),
        "outcome": info.get("outcome"),
        "outcome_label": info.get("outcome_label", ""),
        "reward": round(float(total_reward), 3),
        "steps": steps,
        "duration_s": round(env.sim.time, 2),
        "events": events,
        "frames": frames,
        "telemetry": info.get("telemetry"),
        "final": env.frame(),
    }
    return result
