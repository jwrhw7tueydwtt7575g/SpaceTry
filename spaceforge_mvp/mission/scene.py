"""Build a complete, repeatable mission scene from a MissionSpec.

The scene owns everything that is fixed for a mission: the body, rocket
parameters, goal, hazard schedule, asteroid belts placed along a nominal flight
corridor and the public description sent to the browser.
"""
from __future__ import annotations

import math
from functools import cached_property
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

import numpy as np

from .avatars import AVATARS
from .docking import CAPTURE_M, MAX_SPEED, START
from .bodies import ASTEROID_RADII_M, BODIES, vehicle, BodySpec, RocketSpec
from .params import MissionSpec, validate_spec
from .physics import (
    STORM_END_FRACTION,
    STORM_START_FRACTION,
    MissionSim,
    orbit_achieved,
    reference_action,
)

ROCKET_RADIUS_M = 6.0
PAD_RADIUS_M = {"earth": 1_500.0, "moon": 1_200.0, "mars": 1_500.0}
LANDING_ALT_START_M = {"earth": 12_000.0, "moon": 8_000.0, "mars": 12_000.0}


@dataclass
class AsteroidState:
    id: str
    kind: str  # "asteroid" or "debris"
    field_index: int
    size: str
    radius_m: float
    pos0: Tuple[float, float]
    vel: Tuple[float, float]
    damage: float
    base_damage: float

    def position(self, t: float) -> np.ndarray:
        return np.array(
            [self.pos0[0] + self.vel[0] * t, self.pos0[1] + self.vel[1] * t],
            dtype=np.float64,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "field": self.field_index,
            "size": self.size,
            "radius_m": self.radius_m,
            "pos0": [self.pos0[0], self.pos0[1]],
            "vel": [self.vel[0], self.vel[1]],
            "damage": self.damage,
            "lod": 0 if self.kind == "debris" else 1 + int(self.radius_m > 50),
        }


@dataclass
class MissionScene:
    spec: MissionSpec
    body: BodySpec
    rocket: RocketSpec
    kind: str
    dt_sim: float
    time_limit_s: float
    max_steps: int
    target_altitude_m: float
    start_altitude_m: float
    pad_radius_m: float
    landing_limits: Dict[str, float]
    asteroids: List[AsteroidState]
    hazard_schedule: Dict[str, Any]
    phases: List[Dict[str, Any]]
    nominal_duration_s: float
    nominal_path: List[Dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------- convenience
    def asteroid_positions(self, t: float) -> List[np.ndarray]:
        return [a.position(t) for a in self.asteroids]

    def rocket_stats(self) -> Dict[str, Any]:
        spec = self.spec
        rocket = self.rocket
        fuel_mult = (spec.fuel_pct / 100.0) * spec.mods.fuel_capacity_mult
        thrust_mult = spec.mods.thrust_mult
        gross = rocket.dry_mass_kg + rocket.fuel_capacity_kg * fuel_mult + spec.payload_kg
        weight = gross * self.body.gravity
        first_thrust = rocket.stages[0].thrust_n * thrust_mult
        return {
            "key": rocket.key,
            "name": rocket.name,
            "description": rocket.description,
            "stages": [
                {
                    "dry_mass_kg": s.dry_mass_kg,
                    "fuel_capacity_kg": s.fuel_capacity_kg * fuel_mult,
                    "thrust_n": s.thrust_n * thrust_mult,
                    "exhaust_velocity_mps": s.exhaust_velocity_mps,
                }
                for s in rocket.stages
            ],
            "stage_count": rocket.stage_count,
            "length_m": rocket.length_m,
            "diameter_m": rocket.diameter_m,
            "gross_mass_kg": gross,
            "liftoff_thrust_to_weight": first_thrust / max(weight, 1e-6),
            "delta_v_mps": rocket.delta_v_mps(
                spec.payload_kg, spec.fuel_pct, spec.mods.fuel_capacity_mult
            ),
            "payload_kg": spec.payload_kg,
            "fuel_mass_kg": rocket.fuel_capacity_kg * fuel_mult,
        }

    @cached_property
    def analysis(self):
        from .verification import evaluate
        return evaluate(self)

    def public_dict(self) -> Dict[str, Any]:
        spec = self.spec
        body = self.body
        hazard = self.hazard_schedule
        landing_limits = dict(self.landing_limits)
        return {
            **self.analysis,
            "mission": {
                "summary": spec.summary_text(),
                "mission_type": spec.mission_type,
                "resolved_kind": self.kind,
                "target": spec.target,
                "difficulty": spec.difficulty,
                "prompt": spec.prompt,
                "assumptions": list(spec.assumptions),
                "improvements": list(spec.improvements),
                "episodes": spec.episodes,
            },
            "spec": spec.to_dict(),
            "avatar": {**AVATARS[spec.avatar], **spec.rocket_livery},
            "nominal_path": self.nominal_path,
            "camera_cues": self.hazard_schedule["cues"],
            "station": {"pos": [0., body.radius_m + self.target_altitude_m],
                        "capture_radius_m": CAPTURE_M, "max_speed_mps": MAX_SPEED}
                       if self.kind == "docking" else None,
            "body": {
                "key": body.key,
                "name": body.name,
                "radius_m": body.radius_m,
                "mu_m3_s2": body.mu_m3_s2,
                "color": body.color,
                "atmosphere_cutoff_m": body.atmosphere_cutoff_m,
                "has_atmosphere": body.atmosphere_rho0 > 0.0,
            },
            "rocket": self.rocket_stats(),
            "goal": {
                "type": spec.goal_type,
                "target_altitude_m": self.target_altitude_m,
                "pad_radius_m": self.pad_radius_m,
                "landing_limits": landing_limits,
                "start_altitude_m": self.start_altitude_m,
                "description": {
                    "launch": f"Reach a stable orbit around {body.name}",
                    "transfer": f"Brake into a stable orbit around {body.name}",
                    "landing": f"Land softly on the pad on {body.name}",
                    "docking": f"Dock above {body.name} below {MAX_SPEED} m/s",
                }[self.kind],
            },
            "time_limit_s": self.time_limit_s,
            "dt_sim": self.dt_sim,
            "max_steps": self.max_steps,
            "pad": {"pos": [0.0, body.radius_m], "radius_m": self.pad_radius_m},
            "asteroids": [a.to_dict() for a in self.asteroids if a.kind == "asteroid"],
            "debris": [a.to_dict() for a in self.asteroids if a.kind == "debris"],
            "hazard_schedule": hazard,
            "phases": self.phases,
            "nominal_duration_s": self.nominal_path[-1]["t"],
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "spec": self.spec.to_dict(),
            "public": self.public_dict(),
            "asteroids": [a.to_dict() for a in self.asteroids],
            "nominal_path": self.nominal_path,
        }


def _nearest_frame(frames: List[Dict[str, Any]], t: float) -> Dict[str, Any]:
    if not frames:
        return {"t": 0.0, "pos": np.array([0.0, 0.0]), "vel": np.array([0.0, 0.0])}
    # frames are uniformly spaced in time
    dt = (frames[-1]["t"] - frames[0]["t"]) / max(1, len(frames) - 1)
    index = int(round((t - frames[0]["t"]) / max(dt, 1e-6)))
    index = max(0, min(len(frames) - 1, index))
    return frames[index]


def _nominal_flight(spec: MissionSpec, body: BodySpec) -> Tuple[List[Dict[str, Any]], float]:
    sim = MissionSim(spec, body)
    frames = [{"t": 0., "pos": sim.pos.copy(), "vel": sim.vel.copy(), "alt": sim.altitude_m,
               "fuel": sim.fuel_fraction, "stage": 1, "tilt": math.degrees(sim.tilt),
               "thrust": 0., "pressure": 0., "tanks": [1.] * len(sim.fuel)}]
    max_steps = int(round(sim.time_limit / sim.dt_sim))
    for _ in range(max_steps):
        act, _ = reference_action(sim)
        sim.step((float(act[0]) + 1.0) / 2.0, float(act[1]) * math.pi)
        frames.append(
            {
                "t": sim.time,
                "pos": sim.pos.copy(),
                "vel": sim.vel.copy(),
                "alt": sim.altitude_m,
                "fuel": sim.fuel_fraction,
                "stage": sim.stage + 1,
                "tilt": math.degrees(sim.tilt),
                "thrust": sim.thrust_n,
                "tanks": [round(f/i, 5) for f, i in zip(sim.fuel, sim.initial_fuel)],
                "pressure": .5 * sim._atmosphere(sim.altitude_m)[0] * float(sim.vel @ sim.vel),
            }
        )
        if (
            sim.contact is not None
            or sim.escaped
            or sim.destroyed_cause is not None
            or sim.docking_outcome
            or sim.fuel_fraction <= 0
            or orbit_achieved(sim)
            or sim.time >= sim.time_limit - 1e-9
        ):
            break
    duration = frames[-1]["t"] if frames else 0.0
    return frames, duration


def _build_asteroids(spec: MissionSpec, body: BodySpec, frames: List[Dict[str, Any]], duration: float) -> List[AsteroidState]:
    hazards = spec.hazards
    rng = np.random.default_rng(spec.seed)
    asteroids: List[AsteroidState] = []
    n_fields = len(hazards.asteroids)
    if duration <= 0.0:
        duration = spec.resolved_time_limit_s()

    for field_index, field_cfg in enumerate(hazards.asteroids):
        if field_cfg.count <= 0:
            continue
        # spread field encounter times evenly along the nominal flight
        fraction = (field_index + 0.5) / max(1, n_fields)
        t_field = max(2.0, fraction * duration)
        radius = ASTEROID_RADII_M.get(field_cfg.size, ASTEROID_RADII_M["medium"])
        if spec.resolved_kind() == "docking":
            radius *= .01
        # lateral spread chosen so a field has a modest chance of clipping the
        # flight corridor; bigger / faster fields are a little more dangerous
        expected_hits = 0.24 * (1.0 + 0.08 * (field_cfg.speed_mps / 120.0 - 1.0))
        sigma = max(radius * 4.0, field_cfg.count * 2.0 * (radius + ROCKET_RADIUS_M) / (math.sqrt(2.0 * math.pi) * expected_hits))
        for j in range(field_cfg.count):
            t_hit = max(0.5, t_field + float(rng.normal(0.0, 1.2)))
            frame = _nearest_frame(frames, t_hit)
            pos_nom = np.asarray(frame["pos"], dtype=np.float64)
            vel_nom = np.asarray(frame["vel"], dtype=np.float64)
            speed_nom = float(np.linalg.norm(vel_nom))
            if speed_nom > 1e-6:
                tangent = vel_nom / speed_nom
            else:
                tangent = np.array([0.0, 1.0])
            normal = np.array([-tangent[1], tangent[0]])
            lateral = float(rng.normal(0.0, sigma))
            intercept = pos_nom + lateral * normal
            angle = math.atan2(normal[1], normal[0]) + float(rng.normal(0.0, 0.55))
            if rng.random() < 0.5:
                angle += math.pi
            speed = float(field_cfg.speed_mps) * float(rng.uniform(0.75, 1.25))
            ast_vel = np.array([math.cos(angle), math.sin(angle)], dtype=np.float64) * speed
            pos0 = intercept - ast_vel * t_hit
            base_damage = 0.2 + 0.5 * (radius / 110.0) + 0.0009 * field_cfg.speed_mps
            asteroids.append(
                AsteroidState(
                    id=f"a{field_index}_{j}",
                    kind="asteroid",
                    field_index=field_index,
                    size=field_cfg.size,
                    radius_m=radius,
                    pos0=(float(pos0[0]), float(pos0[1])),
                    vel=(float(ast_vel[0]), float(ast_vel[1])),
                    damage=float(base_damage),
                    base_damage=float(base_damage),
                )
            )

    if hazards.debris:
        n_debris = 28
        windows = [w for w in spec.hazard_timeline if w["type"] == "debris"]
        for j in range(n_debris):
            t_hit = float(rng.uniform(0.12, 0.92)) * duration
            if windows:
                window = windows[j % len(windows)]
                t_hit = float(rng.uniform(window["start_s"], window["end_s"]))
            frame = _nearest_frame(frames, t_hit)
            pos_nom = np.asarray(frame["pos"], dtype=np.float64)
            vel_nom = np.asarray(frame["vel"], dtype=np.float64)
            speed_nom = float(np.linalg.norm(vel_nom))
            tangent = vel_nom / speed_nom if speed_nom > 1e-6 else np.array([0.0, 1.0])
            normal = np.array([-tangent[1], tangent[0]])
            lateral = float(rng.normal(0.0, 700.0))
            intercept = pos_nom + lateral * normal
            angle = float(rng.uniform(0.0, 2.0 * math.pi))
            speed = float(rng.uniform(120.0, 260.0))
            debris_vel = np.array([math.cos(angle), math.sin(angle)], dtype=np.float64) * speed
            pos0 = intercept - debris_vel * t_hit
            base_damage = 0.055
            asteroids.append(
                AsteroidState(
                    id=f"d{j}",
                    kind="debris",
                    field_index=-1,
                    size="small",
                    radius_m=2.5,
                    pos0=(float(pos0[0]), float(pos0[1])),
                    vel=(float(debris_vel[0]), float(debris_vel[1])),
                    damage=base_damage,
                    base_damage=base_damage,
                )
            )
    return asteroids


def build_scene(spec: MissionSpec) -> MissionScene:
    spec = validate_spec(spec)
    body = BODIES[spec.resolved_body()]
    rocket = vehicle(spec)
    kind = spec.resolved_kind()
    dt_sim = 0.25 if kind == "landing" else 1.0
    time_limit = spec.resolved_time_limit_s()
    max_steps = int(round(time_limit / dt_sim))
    target_altitude_m = 0.0 if kind == "landing" else float(spec.resolved_altitude_km() or 0.0) * 1_000.0
    start_altitude_m = LANDING_ALT_START_M[body.key] if kind == "landing" else (0. if kind == "launch" else target_altitude_m)
    pad_radius_m = float(spec.landing_precision_m or PAD_RADIUS_M[body.key])

    # matching hazard schedule used by MissionSim
    hazards = spec.hazards
    schedule: Dict[str, Any] = {
        "difficulty": spec.difficulty,
        "difficulty_factor": {"easy": 0.6, "normal": 1.0, "hard": 1.5}.get(spec.difficulty, 1.0),
        "engine_failure": bool(hazards.engine_failure),
        "engine_failure_time_s": None,
        "engine_failure_duration_s": 0.0,
        "fuel_leak": bool(hazards.fuel_leak),
        "fuel_leak_rate_kg_s": 0.0,
        "sensor_failure": bool(hazards.sensor_failure),
        "sensor_window": None,
        "solar_storm": bool(hazards.solar_storm),
        "storm_window": None,
        "storm_timing": hazards.solar_storm_timing,
        "wind": bool(hazards.wind),
        "debris": bool(hazards.debris),
    }
    diff_factor = schedule["difficulty_factor"]
    if hazards.engine_failure and hazards.engine_failure_time_s is not None:
        schedule["engine_failure_time_s"] = float(hazards.engine_failure_time_s)
        schedule["engine_failure_duration_s"] = 6.0 * diff_factor
    if hazards.fuel_leak:
        total_initial = rocket.fuel_capacity_kg * (spec.fuel_pct / 100.0) * spec.mods.fuel_capacity_mult
        schedule["fuel_leak_rate_kg_s"] = total_initial * 0.00018 * diff_factor
    if hazards.solar_storm:
        start_frac = STORM_START_FRACTION.get(hazards.solar_storm_timing, 0.65)
        schedule["storm_window"] = [time_limit * start_frac, time_limit * STORM_END_FRACTION]
    if hazards.sensor_failure:
        schedule["sensor_window"] = [time_limit * 0.35, time_limit * 0.75]

    frames, duration = _nominal_flight(spec, body)
    asteroids = _build_asteroids(spec, body, frames, duration)

    phases, schedule["timeline"], schedule["cues"] = _blueprint(kind, frames, duration, spec, schedule)

    nominal_path = [
        {"t": round(f["t"], 3), "pos": [round(float(x), 4) for x in f["pos"]],
         "stage": f["stage"], "tanks": f["tanks"], "tilt": round(f["tilt"], 2), "fuel": round(f["fuel"], 4),
         "alt": round(f["alt"], 2), "speed": round(math.hypot(*f["vel"]), 3), "thrust": round(f["thrust"], 2)}
        for f in frames[:-1:max(1, len(frames) // 120)] + frames[-1:]
    ]

    landing_limits = {
        "max_touch_speed_mps": 7.0 if body.key != "moon" else 5.5,
        "max_tangential_speed_mps": 7.0 if body.key != "moon" else 5.5,
        "max_tilt_deg": 25.0,
        "pad_radius_m": pad_radius_m,
    }

    return MissionScene(
        spec=spec,
        body=body,
        rocket=rocket,
        kind=kind,
        dt_sim=dt_sim,
        time_limit_s=time_limit,
        max_steps=max_steps,
        target_altitude_m=target_altitude_m,
        start_altitude_m=start_altitude_m,
        pad_radius_m=pad_radius_m,
        landing_limits=landing_limits,
        asteroids=asteroids,
        hazard_schedule=schedule,
        phases=phases,
        nominal_duration_s=duration,
        nominal_path=nominal_path,
    )


def _blueprint(kind, frames, duration, spec, schedule):
    """Estimated cue times come from the reference flight. Events in replays are measured."""
    phases, timeline, cues = [], [], []

    def phase(key, label, at, camera="chase"):
        item = {"key": key, "label": label, "t": round(min(at, duration), 3)}
        phases.append(item)
        cues.append({**item, "camera": camera})

    if kind == "launch":
        phase("launch", "Liftoff", 0)
        phase("ascent", "Ascent", min(12., duration * .15))
        peak = max(frames, key=lambda frame: frame["pressure"])
        cues.append({"key": "max_q", "label": "Peak air pressure", "t": peak["t"], "camera": "chase"})
        for prev, frame in zip(frames, frames[1:]):
            if frame["stage"] != prev["stage"]:
                phase("staging", f"Stage {prev['stage']} separates", frame["t"], "cutaway")
        coast = next((f["t"] for f in frames if f["alt"] > 50000 and not f["thrust"]), None)
        if coast is not None:
            phase("coast", "Coasting", coast, "control")
        phase("orbit", "Orbit target", duration, "control")
    elif kind == "transfer":
        phase("coast", "Approach", 0, "control")
        phase("insertion", "Insertion burn", next((f["t"] for f in frames if f["thrust"]), duration))
        phase("orbit", "Orbit target", duration, "control")
    elif kind == "landing":
        phase("coast", "Descent", 0)
        phase("braking", "Braking burn", next((f["t"] for f in frames if f["alt"] < .55 * frames[0]["alt"]), duration))
        phase("landing", "Touchdown", duration, "top")
    else:
        phase("rendezvous", "Rendezvous", 0)
        phase("approach", "Final approach", next((f["t"] for f in frames if math.hypot(f["pos"][0], f["pos"][1]-frames[0]["pos"][1]+START[1]) <= 5), duration))
        phase("docking", "Docking port", duration, "cockpit")
    phases.sort(key=lambda event: event["t"])
    for index, item in enumerate(phases):
        item["end_s"] = phases[index+1]["t"] if index+1 < len(phases) else spec.time_limit_s

    custom = spec.hazard_timeline
    for key in ("engine_failure", "solar_storm", "sensor_failure", "fuel_leak", "wind", "debris"):
        if not schedule[key]:
            continue
        intervals = [(e["start_s"], e["end_s"]) for e in custom if e["type"] == key]
        if not intervals:
            if key == "engine_failure":
                start = schedule["engine_failure_time_s"]
                intervals = [(start, start + schedule["engine_failure_duration_s"])]
            elif key in ("solar_storm", "sensor_failure"):
                intervals = [schedule["storm_window" if key == "solar_storm" else "sensor_window"]]
            else:
                intervals = [(0., spec.time_limit_s)]
        elif key in ("solar_storm", "sensor_failure"):
            schedule["storm_window" if key == "solar_storm" else "sensor_window"] = list(intervals[0])
        elif key == "engine_failure":
            schedule["engine_failure_time_s"] = intervals[0][0]
            schedule["engine_failure_duration_s"] = intervals[0][1] - intervals[0][0]
        for start, end in intervals:
            timeline.append({"type": key, "label": key.replace("_", " ").capitalize(),
                             "start_s": start, "end_s": min(end, spec.time_limit_s)})
    fields = spec.hazards.asteroids
    for index, belt in enumerate(fields):
        if belt.count:
            at = max(2., (index + .5) * duration / len(fields))
            timeline.append({"type": "asteroids", "label": f"Field {index+1}", "start_s": at,
                             "end_s": min(at + 2., spec.time_limit_s)})
    for item in timeline:
        cues.append({"key": item["type"], "label": item["label"], "t": item["start_s"], "camera": "chase"})
    return phases, sorted(timeline, key=lambda e: e["start_s"]), sorted(cues, key=lambda e: e["t"])
