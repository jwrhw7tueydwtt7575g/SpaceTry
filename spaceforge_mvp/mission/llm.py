"""Turn a plain-English mission prompt into structured, editable parameters.

The only LLM provider used is CommandCode's OpenAI-compatible chat endpoint
(``deepseek/deepseek-v4-flash`` by default).  The API key is read from the
``CMD_API_KEY`` environment variable (a local, git-ignored ``.env`` is also
read).  If the network or model response fails, a deterministic keyword parser
produces the same structured parameters so the app always stays usable.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .avatars import AVATARS, infer_avatar
from .params import (
    GOALS,
    CAMERAS,
    THEMES,
    ASTEROID_SIZES,
    DIFFICULTIES,
    MISSION_TYPES,
    ROCKET_TYPES,
    STORM_TIMINGS,
    TARGETS,
    AsteroidField,
    HazardsConfig,
    MissionSpec,
    validate_spec,
)

DEFAULT_ENDPOINT = "https://api.commandcode.ai/provider/v1/chat/completions"
DEFAULT_MODEL = "deepseek/deepseek-v4-flash"
DEFAULT_EPISODES = 48


def _load_dotenv() -> None:
    root = Path(__file__).resolve().parents[2]
    env_path = root / ".env"
    if not env_path.is_file():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key in ("CMD_MODEL", "CMD_API_KEY") and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


def _llm_config() -> Dict[str, Optional[str]]:
    _load_dotenv()
    return {
        "endpoint": DEFAULT_ENDPOINT,
        "model": os.environ.get("CMD_MODEL", DEFAULT_MODEL),
        "api_key": os.environ.get("CMD_API_KEY"),
    }


SYSTEM_PROMPT = """You convert a short plain-English rocket mission into STRICT JSON.
Return one JSON object only. No markdown, no prose outside JSON.
Schema:
{
  "mission_type": "launch" | "landing" | "transfer" | "docking",
  "target": "orbit" | "moon" | "mars" | "landing" | "station",
  "goal_type": "orbit" | "orbit_insertion" | "landing" | "docking",
  "avatar": spacecraft design id,
  "sound_enabled": boolean (false unless requested),
  "rocket_livery": optional object with primary, secondary, accent as #rrggbb,
  "arrival_profile": "local" or "earth_transfer" (only for transfer from Earth to the Moon or Mars),
  "solar_pressure": boolean (only true if explicitly requested),
  "target_eccentricity": number from 0 to 0.25 (default 0),
  "camera_default": "chase" | "cockpit" | "cutaway" | "control" | "free" | "top",
  "skybox_theme": "realistic" | "nebula" | "dawn" | "stormy",
  "landing_precision_m": number or null,
  "hazard_timeline": [{"type": hazard name, "start_s": seconds, "end_s": seconds}],
  "rocket_type": "light" | "medium" | "heavy",
  "fuel_pct": number (10-100),
  "payload_kg": number (0-5000),
  "target_altitude_km": number or null,
  "hazards": {
    "asteroids": [{"count": int, "size": "small"|"medium"|"large", "speed_mps": number}],
    "engine_failure": boolean,
    "engine_failure_time_s": number or null,
    "fuel_leak": boolean,
    "sensor_failure": boolean,
    "solar_storm": boolean,
    "solar_storm_timing": "early" | "mid" | "late",
    "wind": boolean,
    "debris": boolean
  },
  "difficulty": "easy" | "normal" | "hard",
  "time_limit_s": number or null,
  "episodes": int (1-300),
  "assumptions": [short strings describing defaults you filled in]
}
Rules:
- Use goal_type orbit for launch, orbit_insertion for transfer, landing for touchdown.
- "dock with the station" means docking for both mission_type and goal_type. Use target station for Earth, moon or mars for a station above those bodies.
- "3 asteroid fields" means exactly three separate entries of 8 rocks each by default.
- Use hazard_timeline only for explicit time ranges, e.g. a fuel_leak from 5 to 10 s.
  Allowed timed hazards are engine_failure, solar_storm, fuel_leak, sensor_failure, wind, debris.
- Default to chase, realistic sky, no livery override, automatic landing precision and no time ranges.
- Pick the best avatar for the description. Assume light pipit, medium alba, heavy kiln when unspecified.
  Record the avatar assumption. Available designs listed below.
- "launch a rocket to orbit" => mission_type "launch", target "orbit".
- "land on the Moon / Mars / Earth" => mission_type "landing", target "moon"/"mars"/"landing".
- "go to the Moon / Mars", "Moon mission", "Mars mission" => mission_type "transfer", target "moon"/"mars".
- target "landing" always means an Earth landing.
- rocket_type: "light" (small/single-stage) for simple landings, "medium" (two-stage) default for orbit, "heavy" (three-stage/big) when requested or for very hard missions.
- Each mention of an asteroid field/belt becomes one entry in hazards.asteroids. If only "an asteroid field" is mentioned, use one entry with count 8, size "medium", speed_mps 120. If the user gives a number of asteroids, put it in count; if they give size/speed, map them.
- "engine failure at 60 s" => engine_failure true and engine_failure_time_s 60.
- "solar storm near the end" => solar_storm true, solar_storm_timing "late".
- Only set a boolean hazard true when the user mentions it.
- Defaults when omitted: fuel_pct 100, payload_kg 500, difficulty "normal", episodes 48, time_limit_s null (auto), target_altitude_km null (auto), hazards all off.
- List every default you filled in inside assumptions (short, plain English)."""
SYSTEM_PROMPT += "\n" + "\n".join(f"{key} = {a['tagline']}" for key, a in AVATARS.items())


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LLMError(RuntimeError):
    pass


def _call_commandcode(prompt: str, timeout_s: float = 25.0) -> Tuple[str, str]:
    cfg = _llm_config()
    if not cfg["api_key"]:
        raise LLMError("CMD_API_KEY is not set")
    body = json.dumps(
        {
            "model": cfg["model"],
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 1600,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        cfg["endpoint"],
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + str(cfg["api_key"]),
            "User-Agent": "SpaceForge/1.0",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout_s) as response:
            payload = json.loads(response.read(131072).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise LLMError(f"LLM HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise LLMError(f"LLM transport error: {type(exc).__name__}") from None
    except json.JSONDecodeError:
        raise LLMError("LLM returned non-JSON response") from None
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"LLM reply missing message: {exc}") from None
    if not isinstance(content, str):
        content = json.dumps(content)
    return content, str(cfg["model"])


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    raise LLMError("LLM did not return a JSON object")


# ---------------------------------------------------------------------------
# Deterministic offline fallback parser
# ---------------------------------------------------------------------------
def _fallback_raw(prompt: str) -> Dict[str, Any]:
    text = prompt.lower()
    for i, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight"), 1):
        text = re.sub(r"\b" + word + r"\s+(?=asteroid|field|attempt|episode|flight|tries|times)", str(i) + " ", text)
    target = "orbit"
    if re.search(r"\bmoon\b|\blunar\b", text):
        target = "moon"
    elif re.search(r"\bmars\b", text):
        target = "mars"
    elif re.search(r"\bland(ing|s|ed)?\b|\btouch\s*down\b", text):
        target = "landing"
    if target in ("moon", "mars"):
        mission_type = "landing" if re.search(r"\bland(ing|s|ed)?\b|\btouch\s*down\b|\bsurface\b", text) else "transfer"
    elif target == "landing":
        mission_type = "landing"
    else:
        mission_type = "transfer" if re.search(r"\btransfer\b|\barrival\b|\barrive\b|\borbit(?:al)? insertion\b", text) else "launch"

    if target in ("orbit", "landing"):
        mission_type = "landing" if target == "landing" else mission_type

    if re.search(r"\bdock(?:ing)?\b|\brendezvous\b", text):
        mission_type = "docking"
        if target not in ("moon", "mars"):
            target = "station"

    rocket = "medium"
    if re.search(r"\b(?:heavy|big|large)\b(?!\s+(?:wind|asteroid|rock\b|storm|debris|payload))|\btitan\b|\bthree[- ]stage\b", text):
        rocket = "heavy"
    elif re.search(r"\b(?:light|lightweight|small|tiny)\b(?!\s+(?:wind|asteroid|rock\b|storm|debris|payload))|\bkestrel\b|\bsingle[- ]stage\b", text):
        rocket = "light"
    if mission_type == "landing" and not re.search(r"\bmedium\b|\bheavy\b|\blarge\b|\bbig\b", text):
        rocket = "light"

    fuel_pct = 100.0
    if re.search(r"\bhalf\s+fuel\b", text):
        fuel_pct = 50.0
    else:
        m = re.search(r"(\d{1,3})\s*%\s*(?:fuel|tank|propellant)", text) or re.search(
            r"(?:fuel|tank)\s*(?:at|to|of)?\s*(\d{1,3})\s*%", text
        )
        if m:
            fuel_pct = float(m.group(1))
    payload = 500.0
    m = re.search(r"(\d+(?:\.\d+)?)\s*kg", text)
    if m:
        payload = float(m.group(1))

    # Negated objects must not create fields. Keep a separate debris switch.
    text = re.sub(r"\b(?:no|without)\s+(?:any\s+)?(?:asteroid(?:s| fields?| belts?)?|debris)\b", "", text)
    asteroids: List[Dict[str, Any]] = []
    field_count = 0
    m = re.search(r"(\d+)\s+(?:asteroid|rock)\s*(?:fields?|belts?|clouds?|showers?)", text)
    if m:
        field_count = int(m.group(1))
    elif re.search(r"\basteroids?\b|\basteroid\s+(field|belt)\b|\brocks?\b|\bmeteor", text):
        field_count = 1
    if field_count:
        size = "medium"
        if re.search(r"\b(?:large|big|huge)\s+(?:asteroid|rock|meteor)", text):
            size = "large"
        elif re.search(r"\b(?:small|tiny)\s+(?:asteroid|rock|meteor)", text):
            size = "small"
        speed = 120.0
        m_speed = re.search(r"(?:asteroids?|rocks?|meteors?)(?: fields?| belts?)?\s+(?:(?:moving|travelling|traveling|flying) )?(?:at |speed )?(\d+(?:\.\d+)?)\s*(k?m)\s*/\s*s\b", text)
        if m_speed:
            speed = float(m_speed.group(1)) * (1000 if m_speed[2]=="km" else 1)
        per_field = 8
        m_count = re.search(r"(\d+)\s+(?:(?:small|medium|large)\s+)?(?:asteroids|rocks|meteors)\b", text)
        if m_count:
            per_field = int(m_count.group(1))
        asteroids = [{"count": per_field, "size": size, "speed_mps": speed} for _ in range(min(field_count, 8))]

    engine_failure = bool(re.search(r"engine\s*(failure|fail|fails|outage|shutdown)|engine\s+fails", text))
    engine_time: Optional[float] = None
    if engine_failure:
        m = re.search(r"engine\s*(?:failure|fails?|outage|shutdown)\s+(?:at|after)\s*(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)\b", text)
        engine_time = float(m.group(1)) if m else 60.0
    fuel_leak = bool(re.search(r"fuel\s+leak|leaking\s+fuel|leak(?:ing)?\s+propellant", text))
    sensor_failure = bool(re.search(r"sensor\s*(failure|fail|fails|outage)|sensors?\s+fail", text))
    solar_storm = bool(re.search(r"solar\s+storm|\bstorm\b|\bradiation\b", text))
    storm_timing = "late"
    if solar_storm:
        if re.search(r"\bearly\b|\bstart\b|\bbeginning\b", text):
            storm_timing = "early"
        elif re.search(r"\bmid\b|\bmiddle\b|\bhalfway\b", text):
            storm_timing = "mid"
        elif re.search(r"\bnear the end\b|\bend\b|\blate\b|\bfinal\b", text):
            storm_timing = "late"
    wind = bool(re.search(r"\bwind\b|\bgale\b|\bgust", text))
    debris = bool(re.search(r"\bdebris\b|\bshrapnel\b|\bmicrometeor", text))

    difficulty = "normal"
    if re.search(r"\beasy\b|\bsimple\b|\bgentle\b", text):
        difficulty = "easy"
    elif re.search(r"\bhard\b|\bdifficult\b|\bbrutal\b|\bextreme\b", text):
        difficulty = "hard"

    episodes = DEFAULT_EPISODES
    m = re.search(r"(\d+)\s*(?:training\s+)?(?:episodes|attempts|tries|runs|flights|times|approaches)\b", text)
    if m:
        episodes = int(m.group(1))

    time_limit: Optional[float] = None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|seconds)\s*(?:time\s*limit|limit)", text) or re.search(
        r"time\s*limit\s*(?:of|to|at)?\s*(\d+(?:\.\d+)?)\s*(?:s|sec|seconds)?", text
    )
    if m:
        time_limit = float(m.group(1))

    alt: Optional[float] = None
    m = re.search(r"(\d+(?:\.\d+)?)\s*km\s*(?:high\s*)?orbit", text) or re.search(
        r"orbit\s*(?:at|of)\s*(\d+(?:\.\d+)?)\s*km", text
    )
    if m:
        alt = float(m.group(1))

    precision = re.search(r"(?:within|precision(?: of)?|radius(?: of)?)\s+(\d+(?:\.\d+)?)\s*m(?:et(?:er|re)s?)?\b", text)
    windows = []
    for match in re.finditer(r"(engine failure|solar storm|sensor failure|wind|fuel leak|debris)\s+from\s+(\d+)\s*(?:seconds?|s)?\s*to\s*(\d+)", text):
        windows.append({"type": match[1].replace(" ", "_"), "start_s": int(match[2]), "end_s": int(match[3])})
    camera = next((c for c in CAMERAS if re.search(r"\b" + c + r"\b", text)), "chase")
    return {
        "mission_type": mission_type,
        "goal_type": GOALS[mission_type],
        "avatar": infer_avatar(prompt, rocket),
        "target_eccentricity": float(ecc[1]) if (ecc:=re.search(r"eccentricity\s*(?:of\s*)?(0?\.\d+)", text)) else 0.,
        "engine_profile": "rs25" if re.search(r"rs-?25", text) else "design",
        "camera_default": camera,
        "sound_enabled": bool(re.search(r"\b(?:(?:enable|with|turn on) (?:sound|audio)|(?:sound|audio) on)\b", text)),
        "skybox_theme": next((c for c in THEMES if c in text), "realistic"),
        "landing_precision_m": float(precision[1]) if precision else None,
        "hazard_timeline": windows,
        "target": target,
        "rocket_type": rocket,
        "fuel_pct": fuel_pct,
        "payload_kg": payload,
        "target_altitude_km": alt,
        "hazards": {
            "asteroids": asteroids,
            "engine_failure": engine_failure,
            "engine_failure_time_s": engine_time,
            "fuel_leak": fuel_leak,
            "sensor_failure": sensor_failure,
            "solar_storm": solar_storm,
            "solar_storm_timing": storm_timing,
            "wind": wind,
            "debris": debris,
        },
        "difficulty": difficulty,
        "time_limit_s": time_limit,
        "episodes": episodes,
        "assumptions": [],
    }


# ---------------------------------------------------------------------------
# Normalisation: tolerate imperfect model output and record assumptions
# ---------------------------------------------------------------------------
def _merge_assumptions(raw_assumptions: Any, extra: List[str]) -> List[str]:
    out: List[str] = []
    if isinstance(raw_assumptions, list):
        for item in raw_assumptions:
            text = str(item).strip()
            if text and text not in out:
                out.append(text[:200])
    for text in extra:
        if text and text not in out:
            out.append(text)
    return out[:12]


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _coerce_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or abs(number) == float("inf"):
        return default
    return number


def normalize_mission_dict(raw: Mapping[str, Any], prompt: str, provider: str) -> MissionSpec:
    assumptions: List[str] = []
    for key in ("fuel_pct","payload_kg","episodes","time_limit_s","target_altitude_km","target_eccentricity","landing_precision_m"):
        if raw.get(key) is not None and type(raw[key]) not in (int,float):
            raise ValueError("Invalid model quantity")
    target = str(raw.get("target", "orbit")).strip().lower()
    if target not in TARGETS:
        assumptions.append(f"Assumed target 'orbit' (unrecognised target '{target}')")
        target = "orbit"
    mission_type = str(raw.get("mission_type", "")).strip().lower()
    if mission_type not in MISSION_TYPES:
        if target == "landing":
            mission_type = "landing"
        elif target in ("moon", "mars"):
            mission_type = "transfer"
        else:
            mission_type = "launch"
        assumptions.append(f"Assumed mission type '{mission_type}'")
    rocket_type = str(raw.get("rocket_type", "")).strip().lower()
    if rocket_type not in ROCKET_TYPES:
        rocket_type = "light" if target == "landing" else "medium"
        assumptions.append(f"Assumed a {rocket_type} rocket")
    difficulty = str(raw.get("difficulty", "normal")).strip().lower()
    if difficulty not in DIFFICULTIES:
        difficulty = "normal"
        assumptions.append("Assumed normal difficulty")

    hazards_raw = raw.get("hazards") if isinstance(raw.get("hazards"), Mapping) else {}
    asteroids_raw = hazards_raw.get("asteroids", hazards_raw.get("asteroid_fields", [])) or []
    asteroid_fields: List[AsteroidField] = []
    if isinstance(asteroids_raw, Mapping):
        asteroids_raw = [asteroids_raw]
    if isinstance(asteroids_raw, list):
        if len(asteroids_raw)>8:
            assumptions.append("Only the first eight synthetic fields are modeled.")
        for item in asteroids_raw[:8]:
            if not isinstance(item, Mapping):
                continue
            size = str(item.get("size", "medium")).strip().lower()
            if size not in ASTEROID_SIZES:
                size = "medium"
            requested_speed = item.get("speed_mps",item.get("speed",120))
            requested_count = item.get("count",8)
            if type(requested_speed) not in (float,int) or type(requested_count) is not int:
                raise ValueError("Expected numeric obstacle speed and integer count")
            if not 10<=requested_speed<=1000 or not 0<=requested_count<=60:
                assumptions.append("Synthetic field adjusted to 0–60 objects and 10–1,000 m/s. Check the hazard settings.")
            asteroid_fields.append(
                AsteroidField(
                    count=max(0, min(60, _coerce_int(item.get("count"), 8))),
                    size=size,
                    speed_mps=max(10.0, min(1_000.0, _coerce_float(item.get("speed_mps", item.get("speed")), 120.0))),
                )
            )
    def enabled(key):
        value = hazards_raw.get(key, False)
        return value is True or (isinstance(value, str) and value.lower() == "true")

    engine_failure = enabled("engine_failure")
    ef_time_raw = hazards_raw.get("engine_failure_time_s")
    ef_time = _coerce_float(ef_time_raw, 60.0) if engine_failure else None
    if engine_failure and ef_time_raw is None:
        assumptions.append("Assumed engine failure at 60 s")
    storm_timing = str(hazards_raw.get("solar_storm_timing", "late")).strip().lower()
    if storm_timing not in STORM_TIMINGS:
        storm_timing = "late"
    hazards = HazardsConfig(
        asteroids=asteroid_fields,
        engine_failure=engine_failure,
        engine_failure_time_s=ef_time,
        fuel_leak=enabled("fuel_leak"),
        sensor_failure=enabled("sensor_failure"),
        solar_storm=enabled("solar_storm"),
        solar_storm_timing=storm_timing,
        wind=enabled("wind"),
        debris=enabled("debris"),
    )

    fuel_pct = _coerce_float(raw.get("fuel_pct"), 100.0)
    payload = _coerce_float(raw.get("payload_kg"), 500.0)
    episodes = _coerce_int(raw.get("episodes"), DEFAULT_EPISODES)
    if raw.get("fuel_pct") is None:
        assumptions.append("Assumed a full tank (100% fuel)")
    if raw.get("payload_kg") is None:
        assumptions.append("Assumed 500 kg payload")
    if raw.get("episodes") is None:
        assumptions.append(f"Assumed {DEFAULT_EPISODES} training attempts")
    if raw.get("difficulty") is None:
        assumptions.append("Assumed normal difficulty")
    if raw.get("hazards") is None:
        assumptions.append("Assumed no hazards unless mentioned")
    if raw.get("mission_type") is None and mission_type:
        assumptions.append(f"Assumed mission type '{mission_type}'")
    if raw.get("target") is None:
        assumptions.append(f"Assumed target '{target}'")
    if raw.get("rocket_type") is None:
        assumptions.append(f"Assumed a {rocket_type} rocket")
    tl_raw = raw.get("time_limit_s")
    time_limit = _coerce_float(tl_raw, 0.0) if tl_raw is not None else None
    alt_raw = raw.get("target_altitude_km")
    target_alt = _coerce_float(alt_raw, 0.0) if alt_raw is not None else None

    assumptions = _merge_assumptions(raw.get("assumptions"), assumptions)

    if target == "station" or raw.get("goal_type") == "docking" or re.search(r"\b(dock(?:ing)?|rendezvous)\b", prompt, re.I):
        mission_type = "docking"
    avatar = infer_avatar(prompt, rocket_type, str(raw.get("avatar", "")))
    assumptions.insert(0, f"Selected {AVATARS[avatar]['name']} · {AVATARS[avatar]['tagline'].lower()} for the {rocket_type} rocket.")

    seed_match = re.search(r"\bseed\s*(?:=|:|of)?\s*(\d{1,10})\b",prompt,re.I)
    spec = MissionSpec(
        seed=int(seed_match[1]) if seed_match else 7,
        mission_type=mission_type,
        target=target,
        rocket_type=rocket_type,
        fuel_pct=fuel_pct,
        payload_kg=payload,
        hazards=hazards,
        difficulty=difficulty,
        time_limit_s=time_limit,
        episodes=episodes,
        target_altitude_km=target_alt,
        prompt=prompt,
        assumptions=assumptions,
        goal_type="docking" if mission_type == "docking" else raw.get("goal_type"),
        avatar=avatar,
        target_eccentricity=_coerce_float(raw.get("target_eccentricity"),0.),
        arrival_profile="earth_transfer" if raw.get("arrival_profile")=="earth_transfer" or re.search(r"hohmann|from earth|trans[- ]?lunar",prompt,re.I) else "local",
        solar_pressure=bool(re.search(r"solar (?:radiation )?pressure",prompt,re.I)),
        engine_profile="rs25" if re.search(r"rs-?25",prompt,re.I) else "design",
        rocket_livery=raw.get("rocket_livery") or {},
        landing_precision_m=raw.get("landing_precision_m"),
        skybox_theme=raw.get("skybox_theme", "realistic"),
        camera_default=raw.get("camera_default", "chase"),
        sound_enabled=raw.get("sound_enabled") is True,
        hazard_timeline=raw.get("hazard_timeline") or [],
    )
    spec = validate_spec(spec)
    # A few derived helpful notes that make the assumed goal explicit.
    kind = spec.resolved_kind()
    if kind == "docking":
        extra = ["Goal: approach the station and dock below 0.1 m/s"]
    elif kind == "landing":
        extra = [f"Goal: land softly on {spec.resolved_body().title()}"]
    elif kind == "transfer":
        extra = [f"Goal: brake into orbit around {spec.resolved_body().title()}"]
    else:
        extra = [f"Goal: reach orbit around {spec.resolved_body().title()}"]
    if spec.time_limit_s is not None and time_limit is None:
        extra.append(f"Time limit set to {spec.resolved_time_limit_s():.0f} s for this mission")
    if spec.target_altitude_km is not None and alt_raw is None:
        extra.append(f"Target orbit altitude set to {spec.resolved_altitude_km():.0f} km")
    spec.assumptions = _merge_assumptions(spec.assumptions, extra)
    from .provenance import describe
    spec.provenance = {}
    describe(spec, "LLM suggestion" if provider.startswith("commandcode") else "Mission preset", raw)
    for key in ("fuel_pct","payload_kg","episodes","time_limit_s","target_altitude_km","target_eccentricity","landing_precision_m"):
        if raw.get(key) is not None and _coerce_float(raw[key],float("nan")) != getattr(spec,key):
            spec.assumptions.insert(0,f"Adjusted {key} to {getattr(spec,key)} within the allowed range.")
    if seed_match:
        spec.provenance["seed"]={"source":"User"}
        if int(seed_match[1])!=spec.seed:
            spec.assumptions.insert(0,"Seed limited to unsigned 32-bit range.")
    spec.assumptions = spec.assumptions[:24]
    describe(spec)
    return spec


def parse_prompt(prompt: str, *, offline: bool = False) -> Dict[str, Any]:
    """Parse a mission prompt with the configured LLM, falling back offline."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("Please describe a mission.")
    provider = "commandcode"
    raw: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    try:
        if offline:
            raise LLMError("Local parsing selected")
        content, model = _call_commandcode(prompt)
        raw = _extract_json(content)
        provider = f"commandcode:{model}"
    except Exception:  # Fall back to deterministic local parsing.
        error = "Local parsing selected." if offline else "CommandCode unavailable. Using the offline reader."
        raw = _fallback_raw(prompt)
        provider = "offline-fallback"
        raw.setdefault("assumptions", []).append(error)
    try:
        if provider.startswith("commandcode:"):
            explicit=_fallback_raw(prompt)
            # Respect unambiguous quantities even if a language model rewrites them.
            patterns={
                "payload_kg":r"\b\d+(?:\.\d+)?\s*kg\b",
                "episodes":r"\b\d+\s*(?:training )?(?:attempts|episodes|flights)\b",
                "fuel_pct":r"\b\d+\s*%\s*(?:fuel|tank|propellant)\b",
            }
            for key in ("time_limit_s","target_altitude_km","landing_precision_m"):
                if explicit[key] is not None:
                    raw[key]=explicit[key]
            for key,pattern in patterns.items():
                if len(re.findall(pattern,prompt,re.I))==1:
                    raw[key]=explicit[key]
            if re.search(r"\b(?:no|without)\s+(?:any\s+)?asteroids?\b",prompt,re.I):
                raw.setdefault("hazards",{})["asteroids"]=[]
        spec = normalize_mission_dict(raw, prompt, provider)
    except Exception:
        raw = _fallback_raw(prompt)
        raw.setdefault("assumptions", []).append("Using offline mission parser after an invalid model reply")
        provider = "offline-fallback"
        try:
            spec = normalize_mission_dict(raw, prompt, provider)
        except Exception:
            spec = validate_spec(MissionSpec(prompt=prompt))
        error = "Invalid mission response. Using the offline reader."
    result: Dict[str, Any] = {
        "params": spec.to_dict(),
        "assumptions": list(spec.assumptions),
        "provider": provider,
        "summary": spec.summary_text(),
    }
    if provider == "offline-fallback":
        result["fallback_reason"] = error
    return result
