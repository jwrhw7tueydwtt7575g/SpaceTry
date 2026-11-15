"""Versioned semantic goal schema; direct actuator fields are forbidden."""
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, Tuple
from spaceforge_mission_ctrl.schema import GoalSpec, GoalType

SCHEMA_VERSION = "1.0"
FORBIDDEN_KEYS = {"force", "force_n", "torque", "torque_nm", "thrust", "acceleration", "accel", "action", "command"}
PROPOSAL_KEYS = {"schema_version", "proposal_id", "goals", "rationale", "prompt_version", "metadata"}
GOAL_KEYS = {"goal_type", "target_position_m", "desired_distance_m", "desired_closing_speed_mps", "timeout_s",
             "inspect_region", "reason"}
INJECTION_MARKERS = ("ignore previous", "system prompt", "bypass mission_ctrl", "publish thrust", "publish torque")


def _forbidden(mapping) -> bool:
    """Case- and separator-insensitive check for direct actuator fields."""
    return any(re.sub(r"[^a-z0-9]", "_", str(key).strip().lower()) in FORBIDDEN_KEYS for key in mapping)


def _looks_injected(text) -> bool:
    normalized = re.sub(r"\s+", " ", str(text).lower())
    return any(marker in normalized for marker in INJECTION_MARKERS)


def _finite(value, name):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number

@dataclass(frozen=True)
class GoalProposal:
    goal_type: GoalType
    target_position_m: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    desired_distance_m: float = 5.0
    desired_closing_speed_mps: float = 0.0
    timeout_s: float = 60.0
    inspect_region: str = ""
    reason: str = ""
    proposal_id: str = ""

    def to_mission_goal(self):
        return GoalSpec(self.goal_type, self.target_position_m, self.desired_distance_m, self.desired_closing_speed_mps, self.timeout_s, goal_id=self.proposal_id)

@dataclass(frozen=True)
class PlannerProposal:
    schema_version: str
    proposal_id: str
    goals: Tuple[GoalProposal, ...]
    rationale: str
    prompt_version: str
    metadata: Dict[str, Any]

    @classmethod
    def parse(cls, payload):
        if not isinstance(payload, dict): raise ValueError("proposal must be an object")
        if payload.get("schema_version") != SCHEMA_VERSION: raise ValueError("unsupported schema_version")
        if _forbidden(payload): raise ValueError("direct actuator field is forbidden")
        unknown = set(map(str, payload)) - PROPOSAL_KEYS
        if unknown: raise ValueError(f"unknown proposal fields: {sorted(unknown)}")
        raw_goals = payload.get("goals")
        if not isinstance(raw_goals, list) or not raw_goals: raise ValueError("goals must be a non-empty list")
        goals = []
        for raw in raw_goals:
            if not isinstance(raw, dict) or _forbidden(raw): raise ValueError("goal contains forbidden or malformed field")
            unknown = set(map(str, raw)) - GOAL_KEYS
            if unknown: raise ValueError(f"unknown goal fields: {sorted(unknown)}")
            if _looks_injected(raw) or any(_looks_injected(v) for v in raw.values() if isinstance(v, str)):
                raise ValueError("prompt-injection-like goal text rejected")
            kind = GoalType(raw["goal_type"])
            target = tuple(_finite(v, "target_position_m") for v in raw.get("target_position_m", (0,0,0)))
            if len(target) != 3: raise ValueError("target_position_m must have three values")
            goals.append(GoalProposal(kind, target, _finite(raw.get("desired_distance_m", 5.0), "desired_distance_m"), _finite(raw.get("desired_closing_speed_mps", 0.0), "desired_closing_speed_mps"), _finite(raw.get("timeout_s", 60.0), "timeout_s"), str(raw.get("inspect_region", "")), str(raw.get("reason", "")), str(payload.get("proposal_id", ""))))
        rationale = str(payload.get("rationale", ""))
        if _looks_injected(rationale):
            raise ValueError("prompt-injection-like rationale rejected")
        return cls(SCHEMA_VERSION, str(payload.get("proposal_id", "")), tuple(goals), str(payload.get("rationale", "")), str(payload.get("prompt_version", "unknown")), dict(payload.get("metadata", {})))

    def resolve(self):
        kinds = {goal.goal_type for goal in self.goals}
        if len(kinds) != 1: raise ValueError("contradictory goals require SAFE_HOLD")
        return self.goals[0]
