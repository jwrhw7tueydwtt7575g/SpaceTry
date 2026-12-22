"""Server-owned field descriptions and versioned, canonical run identities."""

from hashlib import sha256
import json

SCHEMA = 3
MODEL = "planar-3.0"
TAGS = ("User", "User-locked", "Mission preset", "LLM suggestion", "Reference citation")
LIMITS = {
    "arrival_profile": ("profile", ["local","earth_transfer"]),
    "solar_pressure": ("boolean",[False,True]),
    "fuel_pct": ("%", [10, 100]),
    "payload_kg": ("kg", [0, 5000]),
    "time_limit_s": ("s", [15, 1200]),
    "episodes": ("attempts", [1, 300]),
    "target_altitude_km": ("km", [60, 2000]),
    "landing_precision_m": ("m", [1, 5000]),
    "target_eccentricity": ("ratio", [0, 0.25]),
    "seed": ("integer", [0, 4294967295]),
    "prompt": ("characters", [0, 4000]),
    "hazards": ("fields", [0, 8]),
    "hazard_timeline": ("windows", [0, 32]),
    "assumptions": ("notes", [0, 24]),
    "improvements": ("changes", [0, 24]),
    "mods": ("multipliers", "fuel/thrust 1–1.6, hull 1–2.5"),
    "rocket_livery": ("sRGB", "primary, secondary, accent #RRGGBB"),
    "sound_enabled": ("boolean", [False, True]),
    "schema_version": ("version", [SCHEMA]),
    "engine_profile": ("profile", ["design", "rs25"]),
}


def digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def flight_hash(spec):
    data = spec.to_dict()
    for key in (
        "avatar",
        "rocket_livery",
        "camera_default",
        "sound_enabled",
        "skybox_theme",
        "prompt",
        "assumptions",
        "provenance",
        "improvements",
    ):
        data.pop(key, None)
    return digest([MODEL, data])


def describe(spec, default="User", provided=None):
    from .params import (
        MissionSpec,
        GOALS,
        TARGETS,
        ROCKET_TYPES,
        DIFFICULTIES,
        THEMES,
        CAMERAS,
        AVATARS,
    )
    from .bodies import BODIES
    from .scene import PAD_RADIUS_M

    data = spec.to_dict()
    prior = data.pop("provenance", {})
    choices = dict(
        mission_type=list(GOALS),
        target=TARGETS,
        rocket_type=ROCKET_TYPES,
        difficulty=DIFFICULTIES,
        avatar=list(AVATARS),
        goal_type=list(GOALS.values()),
        skybox_theme=THEMES,
        camera_default=CAMERAS,
    )
    defaults = MissionSpec().to_dict()
    defaults.update(
        target_altitude_km=BODIES[spec.resolved_body()].default_orbit_alt_km,
        time_limit_s=MissionSpec(
            target=spec.target, goal_type=spec.goal_type
        ).resolved_time_limit_s(),
        landing_precision_m=PAD_RADIUS_M[spec.resolved_body()],
    )
    fields = {}
    for name, value in data.items():
        old = prior.get(name, {})
        source = old.get("source", default) if isinstance(old, dict) else default
        if source not in TAGS or (
            isinstance(old, dict) and "value" in old and old["value"] != value
        ):
            source = "User"
        if provided is not None and name not in provided:
            source = "Mission preset"
        if name == "schema_version":
            source = "Mission preset"
        unit, limits = LIMITS.get(name, ("choice", list(choices.get(name, ()))))
        fields[name] = dict(
            value=value,
            unit=unit,
            range=limits,
            reference=defaults[name],
            source=source,
            basis="Studio defaults · Assumption (unverified)",
        )
    if spec.engine_profile == "rs25":
        fields["engine_profile"]["basis"] = (
            "NASA MSFC · Aerospace Castings, p. 11 (altitude rating)"
        )
    spec.provenance = fields
    return fields
