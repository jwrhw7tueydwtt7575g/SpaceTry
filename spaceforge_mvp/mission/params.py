"""Structured mission parameters produced from a user's mission prompt.

The LLM fills these fields and states every default it assumed; the server
validates and coerces them again so a malformed model reply can never reach the
simulator.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional
from .provenance import SCHEMA, describe
from .avatars import AVATARS, DEFAULTS, livery


GOALS = {"launch": "orbit", "landing": "landing", "transfer": "orbit_insertion", "docking": "docking"}
MISSION_TYPES = tuple(GOALS)
TARGETS = ("orbit", "moon", "mars", "landing", "station")
THEMES = ("realistic", "nebula", "dawn", "stormy")
CAMERAS = ("chase", "cockpit", "cutaway", "control", "free", "top")
TIMED_HAZARDS = ("engine_failure", "solar_storm", "sensor_failure", "wind", "fuel_leak", "debris")
ROCKET_TYPES = ("light", "medium", "heavy")
DIFFICULTIES = ("easy", "normal", "hard")
ASTEROID_SIZES = ("small", "medium", "large")
STORM_TIMINGS = ("early", "mid", "late")


@dataclass
class AsteroidField:
    count: int = 8
    size: str = "medium"
    speed_mps: float = 120.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AsteroidField":
        return cls(
            count=int(_number(data.get("count"), 8)),
            size=str(data.get("size", "medium")).strip().lower(),
            speed_mps=float(_number(data.get("speed_mps", data.get("speed")), 120.0)),
        )


@dataclass
class HazardsConfig:
    asteroids: List[AsteroidField] = field(default_factory=list)
    engine_failure: bool = False
    engine_failure_time_s: Optional[float] = None
    fuel_leak: bool = False
    sensor_failure: bool = False
    solar_storm: bool = False
    solar_storm_timing: str = "late"
    wind: bool = False
    debris: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "asteroids": [a.to_dict() for a in self.asteroids],
            "engine_failure": bool(self.engine_failure),
            "engine_failure_time_s": self.engine_failure_time_s,
            "fuel_leak": bool(self.fuel_leak),
            "sensor_failure": bool(self.sensor_failure),
            "solar_storm": bool(self.solar_storm),
            "solar_storm_timing": self.solar_storm_timing,
            "wind": bool(self.wind),
            "debris": bool(self.debris),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HazardsConfig":
        raw_asteroids = data.get("asteroids", data.get("asteroid_fields", [])) or []
        fields: List[AsteroidField] = []
        if isinstance(raw_asteroids, Mapping):
            # Also tolerate a single field object.
            raw_asteroids = [raw_asteroids]
        for item in raw_asteroids:
            if isinstance(item, Mapping):
                fields.append(AsteroidField.from_dict(item))
        timing = str(data.get("solar_storm_timing", "late")).strip().lower()
        ef_time = data.get("engine_failure_time_s")
        return cls(
            asteroids=fields,
            engine_failure=_flag(data, "engine_failure"),
            engine_failure_time_s=float(ef_time) if ef_time is not None else None,
            fuel_leak=_flag(data, "fuel_leak"),
            sensor_failure=_flag(data, "sensor_failure"),
            solar_storm=_flag(data, "solar_storm"),
            solar_storm_timing=timing if timing in STORM_TIMINGS else "late",
            wind=_flag(data, "wind"),
            debris=_flag(data, "debris"),
        )

    @property
    def has_any(self) -> bool:
        return bool(
            self.asteroids
            or self.engine_failure
            or self.fuel_leak
            or self.sensor_failure
            or self.solar_storm
            or self.wind
            or self.debris
        )


@dataclass
class DesignMods:
    """Design changes applied from the 'How to improve the rocket' report."""

    fuel_capacity_mult: float = 1.0
    thrust_mult: float = 1.0
    hull_mult: float = 1.0
    redundant_engines: bool = False
    better_sensors: bool = False
    shield: bool = False
    soft_capture: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "DesignMods":
        data = data or {}
        return cls(
            fuel_capacity_mult=float(_number(data.get("fuel_capacity_mult"), 1.0)),
            thrust_mult=float(_number(data.get("thrust_mult"), 1.0)),
            hull_mult=float(_number(data.get("hull_mult"), 1.0)),
            redundant_engines=_flag(data, "redundant_engines"),
            better_sensors=_flag(data, "better_sensors"),
            shield=_flag(data, "shield"),
            soft_capture=_flag(data, "soft_capture"),
        )


@dataclass
class MissionSpec:
    mission_type: str = "launch"
    target: str = "orbit"
    rocket_type: str = "medium"
    fuel_pct: float = 100.0
    payload_kg: float = 500.0
    hazards: HazardsConfig = field(default_factory=HazardsConfig)
    difficulty: str = "normal"
    time_limit_s: Optional[float] = None
    episodes: int = 40
    target_altitude_km: Optional[float] = None
    prompt: str = ""
    assumptions: List[str] = field(default_factory=list)
    improvements: List[str] = field(default_factory=list)
    mods: DesignMods = field(default_factory=DesignMods)
    seed: int = 7
    avatar: str = ""
    goal_type: Optional[str] = None
    landing_precision_m: Optional[float] = None
    skybox_theme: str = "realistic"
    hazard_timeline: List[Dict[str, Any]] = field(default_factory=list)
    rocket_livery: Dict[str, str] = field(default_factory=dict)
    camera_default: str = "chase"
    sound_enabled: bool = False
    schema_version: int = SCHEMA
    arrival_profile: str = "local"
    solar_pressure: bool = False
    engine_profile: str = "design"
    target_eccentricity: float = 0.
    provenance: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # ------------------------------------------------------------ serialization
    def to_dict(self) -> Dict[str, Any]:
        return {
            "mission_type": self.mission_type,
            "target": self.target,
            "rocket_type": self.rocket_type,
            "fuel_pct": self.fuel_pct,
            "payload_kg": self.payload_kg,
            "hazards": self.hazards.to_dict(),
            "difficulty": self.difficulty,
            "time_limit_s": self.time_limit_s,
            "episodes": self.episodes,
            "target_altitude_km": self.target_altitude_km,
            "prompt": self.prompt,
            "assumptions": list(self.assumptions),
            "improvements": list(self.improvements),
            "mods": self.mods.to_dict(),
            "seed": self.seed,
            "avatar": self.avatar or DEFAULTS[self.rocket_type],
            "goal_type": self.goal_type or GOALS[self.resolved_kind()],
            "landing_precision_m": self.landing_precision_m,
            "skybox_theme": self.skybox_theme,
            "hazard_timeline": [dict(event) for event in self.hazard_timeline],
            "rocket_livery": dict(self.rocket_livery),
            "camera_default": self.camera_default,
            "sound_enabled": self.sound_enabled,
            "schema_version": self.schema_version,
            "engine_profile": self.engine_profile,
            "arrival_profile": self.arrival_profile,
            "solar_pressure": self.solar_pressure,
            "target_eccentricity": self.target_eccentricity,
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MissionSpec":
        for key in ("hazards", "mods", "rocket_livery"):
            if data.get(key) is not None and not isinstance(data[key], Mapping):
                raise ValueError(f"{key} must be an object")
        for key in ("assumptions", "improvements", "hazard_timeline"):
            if data.get(key) is not None and not isinstance(data[key], list):
                raise ValueError(f"{key} must be a list")
        hazards = HazardsConfig.from_dict(data.get("hazards") or {})
        raw_tl = data.get("time_limit_s")
        raw_alt = data.get("target_altitude_km")
        return cls(
            mission_type=str(data.get("mission_type", "launch")).strip().lower(),
            target=str(data.get("target", "orbit")).strip().lower(),
            rocket_type=str(data.get("rocket_type", "medium")).strip().lower(),
            fuel_pct=float(_number(data.get("fuel_pct"), 100.0)),
            payload_kg=float(_number(data.get("payload_kg"), 500.0)),
            hazards=hazards,
            difficulty=str(data.get("difficulty", "normal")).strip().lower(),
            time_limit_s=float(raw_tl) if raw_tl is not None else None,
            episodes=int(_number(data.get("episodes"), 40)),
            target_altitude_km=float(raw_alt) if raw_alt is not None else None,
            prompt=str(data.get("prompt", "")),
            assumptions=[str(a) for a in (data.get("assumptions") or [])],
            improvements=[str(a) for a in (data.get("improvements") or [])],
            mods=DesignMods.from_dict(data.get("mods")),
            seed=int(_number(data.get("seed"), 7)),
            avatar=str(data.get("avatar") or "").strip().lower(),
            goal_type=data.get("goal_type"),
            landing_precision_m=data.get("landing_precision_m"),
            skybox_theme=data.get("skybox_theme", "realistic"),
            hazard_timeline=data.get("hazard_timeline") or [],
            rocket_livery=livery(data.get("rocket_livery") or {}),
            camera_default=data.get("camera_default", "chase"),
            sound_enabled=data.get("sound_enabled") is True,
            schema_version=int(data.get("schema_version", 1)),
            target_eccentricity=_number(data.get("target_eccentricity"), 0),
            arrival_profile=data.get("arrival_profile","local"),
            solar_pressure=data.get("solar_pressure") is True,
            engine_profile=data.get("engine_profile","design"),
            provenance=data.get("provenance") or {},
        )

    # ----------------------------------------------------------------- defaults
    def resolved_kind(self) -> str:
        if self.goal_type:
            return next(key for key, goal in GOALS.items() if self.goal_type == goal)
        if self.target == "station" or self.mission_type == "docking":
            return "docking"
        if self.target == "landing":
            return "landing"
        if self.target == "orbit":
            return "launch"
        if self.target in ("moon", "mars"):
            return "landing" if self.mission_type == "landing" else "transfer"
        return "launch"

    def resolved_body(self) -> str:
        if self.target in ("moon", "mars"):
            return self.target
        if self.target == "landing":
            return "earth"
        return "earth"

    def resolved_altitude_km(self) -> Optional[float]:
        if self.target_altitude_km is not None:
            return float(self.target_altitude_km)
        kind = self.resolved_kind()
        if kind == "landing":
            return None
        from .bodies import BODIES

        return BODIES[self.resolved_body()].default_orbit_alt_km

    def resolved_time_limit_s(self) -> float:
        if self.time_limit_s is not None:
            return float(self.time_limit_s)
        kind = self.resolved_kind()
        body = self.resolved_body()
        if kind == "docking":
            return 180.0
        if kind == "landing":
            return {"earth": 130.0, "moon": 120.0, "mars": 140.0}[body]
        if kind == "transfer":
            return {"earth": 240.0, "moon": 240.0, "mars": 300.0}[body]
        return {"earth": 500.0, "moon": 300.0, "mars": 420.0}[body]

    def summary_text(self) -> str:
        kind = self.resolved_kind()
        body = self.resolved_body()
        body_name = {"earth": "Earth", "moon": "Moon", "mars": "Mars"}[body]
        if kind == "docking":
            goal = f"station rendezvous above {body_name}"
        elif kind == "landing":
            goal = f"soft landing on {body_name}"
        elif kind == "transfer":
            goal = f"orbit insertion around {body_name}"
        else:
            goal = f"orbit around {body_name}"
        bits = [
            f"{kind.capitalize()} mission ({goal})",
            f"{self.rocket_type} rocket",
            f"{self.fuel_pct:.0f}% fuel",
            f"{self.payload_kg:.0f} kg payload",
        ]
        hz = self.hazards
        if hz.asteroids:
            bits.append(f"{len(hz.asteroids)} asteroid field(s)")
        for key, label in (
            ("engine_failure", "engine failure"),
            ("fuel_leak", "fuel leak"),
            ("sensor_failure", "sensor failure"),
            ("solar_storm", "solar storm"),
            ("wind", "wind"),
            ("debris", "debris"),
        ):
            if getattr(hz, key):
                bits.append(label)
        bits.append(f"{self.difficulty} difficulty")
        bits.append(f"{self.resolved_time_limit_s():.0f} s limit")
        bits.append(f"{self.episodes} training attempts")
        return " · ".join(bits)


def _flag(data: Mapping[str, Any], key: str, default: bool = False) -> bool:
    """Parse explicit JSON-style booleans without treating 'false' as truthy."""
    if key not in data or data[key] is None:
        return default
    value = data[key]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
    raise ValueError(f"{key} must be a boolean")


def _number(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number != number or abs(number) == float("inf"):
        return default
    return number


def validate_spec(spec: MissionSpec) -> MissionSpec:
    """Validate ranges and normalise labels; raises ValueError on bad input."""
    spec.mission_type = str(spec.mission_type).strip().lower()
    spec.target = str(spec.target).strip().lower()
    spec.rocket_type = str(spec.rocket_type).strip().lower()
    spec.difficulty = str(spec.difficulty).strip().lower()
    if spec.mission_type not in MISSION_TYPES:
        raise ValueError(f"mission_type must be one of {MISSION_TYPES}")
    if spec.target not in TARGETS:
        raise ValueError(f"target must be one of {TARGETS}")
    if spec.rocket_type not in ROCKET_TYPES:
        raise ValueError(f"rocket_type must be one of {ROCKET_TYPES}")
    if spec.difficulty not in DIFFICULTIES:
        raise ValueError(f"difficulty must be one of {DIFFICULTIES}")
    if spec.goal_type is not None and spec.goal_type not in GOALS.values():
        raise ValueError("Unknown flight goal")
    spec.mission_type = spec.resolved_kind()
    spec.goal_type = GOALS[spec.mission_type]
    if spec.mission_type == "launch":
        spec.target = "orbit"
    elif spec.target not in ("mars", "moon"):
        spec.target = {"docking": "station", "landing": "landing", "transfer": "orbit"}[spec.mission_type]
    spec.avatar = str(spec.avatar).strip().lower()
    if spec.avatar not in AVATARS:
        spec.avatar = DEFAULTS[spec.rocket_type]
    spec.rocket_livery = livery(spec.rocket_livery)
    if spec.skybox_theme not in THEMES:
        spec.skybox_theme = "realistic"
    if spec.camera_default not in CAMERAS:
        spec.camera_default = "chase"
    if spec.landing_precision_m is not None:
        spec.landing_precision_m = max(1, min(5000, _number(spec.landing_precision_m, 100)))
    spec.prompt = spec.prompt[:4000]
    spec.assumptions = [s[:240] for s in spec.assumptions[:24]]
    spec.improvements = [s[:64] for s in spec.improvements[:24]]
    spec.fuel_pct = max(10.0, min(100.0, float(spec.fuel_pct)))
    spec.payload_kg = max(0.0, min(5_000.0, float(spec.payload_kg)))
    spec.episodes = int(max(1, min(300, int(spec.episodes))))
    if spec.target_altitude_km is not None:
        spec.target_altitude_km = max(60.0, min(2_000.0, float(spec.target_altitude_km)))
    spec.time_limit_s = _clamp_time(spec.resolved_time_limit_s())
    # Custom windows replace the default for their own hazard only.
    windows = []
    for event in spec.hazard_timeline[:32]:
        if not isinstance(event, Mapping) or event.get("type") not in TIMED_HAZARDS:
            raise ValueError("Unknown timed hazard")
        start = max(0., min(spec.time_limit_s - 1., _number(event.get("start_s"), 0.)))
        end = max(start + 1., min(spec.time_limit_s, _number(event.get("end_s"), spec.time_limit_s)))
        windows.append({"type": event["type"], "start_s": start, "end_s": end})
        setattr(spec.hazards, event["type"], True)
    spec.hazard_timeline = sorted(windows, key=lambda event: event["start_s"])
    for event in spec.hazard_timeline:
        if event["type"] == "engine_failure":
            spec.hazards.engine_failure_time_s = event["start_s"]
            break
    if spec.hazards.engine_failure:
        start = spec.hazards.engine_failure_time_s
        spec.hazards.engine_failure_time_s = min(spec.time_limit_s - 1., max(0., _number(start, 60.)))
    else:
        spec.hazards.engine_failure_time_s = None
    if spec.hazards.solar_storm_timing not in STORM_TIMINGS:
        spec.hazards.solar_storm_timing = "late"
    cleaned_fields: List[AsteroidField] = []
    for field_cfg in spec.hazards.asteroids[:8]:
        size = str(field_cfg.size).strip().lower()
        if size not in ASTEROID_SIZES:
            size = "medium"
        cleaned_fields.append(
            AsteroidField(
                count=int(max(0, min(60, int(field_cfg.count)))),
                size=size,
                speed_mps=float(max(10.0, min(1_000.0, float(field_cfg.speed_mps)))),
            )
        )
    spec.hazards.asteroids = cleaned_fields
    spec.mods.fuel_capacity_mult = float(max(1.0, min(1.6, spec.mods.fuel_capacity_mult)))
    spec.mods.thrust_mult = float(max(1.0, min(1.6, spec.mods.thrust_mult)))
    spec.mods.hull_mult = float(max(1.0, min(2.5, spec.mods.hull_mult)))
    if spec.schema_version not in (1, 2, SCHEMA) or not isinstance(spec.provenance, dict):
        raise ValueError("Unsupported mission schema")
    spec.schema_version = SCHEMA
    if spec.arrival_profile not in ("local","earth_transfer"):
        raise ValueError("Unknown arrival profile")
    if spec.goal_type!="orbit_insertion" or spec.target not in ("moon","mars"):
        spec.arrival_profile="local"
    if spec.goal_type == "docking":
        spec.solar_pressure = False
    if spec.engine_profile not in ("design", "rs25"):
        raise ValueError("Unknown propulsion profile")
    spec.target_eccentricity = min(.25, max(0., _number(spec.target_eccentricity, 0))) if spec.goal_type in ("orbit", "orbit_insertion") else 0.
    spec.seed = min(2**32 - 1, max(0, int(spec.seed)))
    describe(spec, default="Mission preset")
    return spec


def _clamp_time(value: float) -> float:
    return float(max(15.0, min(1_200.0, float(value))))
