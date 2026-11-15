"""Deterministic action filtering, separate from goal validation.

The filter is the same closing-speed envelope as the v2 runtime-assurance
filter in ``spaceforge_mvp.control.rta``, applied in newtons:

* The envelope limits closing speed (the rate range shrinks) as a function of
  range: a braking curve outside the keep-out radius that ends at
  ``max_closing_speed_mps`` on its edge, tapering inside it to half the docking
  speed at contact, plus a capture-sphere fly-through test. It is sized from the
  configured authority (``min(max_force_n) / vehicle_mass_kg``).
* Each command is clipped to the configured and goal force limits, then its
  next control period is predicted (8 samples). A command that stays inside the
  envelope passes.
* A command that would leave it is replaced by zero thrust if coasting is safe,
  and otherwise by a brake on the closing component of velocity
  (``spaceforge_mvp.control.rta.envelope_correction``). A vehicle opening range
  is never pushed back toward the target.
* Rejected goals, SAFE_HOLD, an empty tank and stale telemetry hold, but they
  still brake when coasting would break the envelope. ABORT always brakes.

mission_ctrl has no guidance law of its own: it never steers toward a goal,
it only decides what of a requested command may reach the thrusters.
"""
import numpy as np

from spaceforge_mvp.config import SafetyConfig
from spaceforge_mvp.control.rta import envelope_correction, speed_sized_brake
from spaceforge_mvp.safety.mission_safety import predict_unsafe

from .schema import ActuatorCommand, ConstraintConfig, FilterResult, GoalSpec, GoalType, ReasonCode, Telemetry
from .validation import validate_goal

_HOLD_CODES = (
    ReasonCode.FUEL_BELOW_FLOOR, ReasonCode.INVALID_GOAL_TYPE, ReasonCode.INVALID_VECTOR,
    ReasonCode.INVALID_TIMEOUT, ReasonCode.ACTUATOR_LIMIT_EXCEEDED, ReasonCode.STALE_TELEMETRY,
    ReasonCode.KEEP_OUT_VIOLATION, ReasonCode.CLOSING_SPEED_EXCEEDED,
)


def safety_config(constraints: ConstraintConfig) -> SafetyConfig:
    """The simulator's SafetyConfig equivalent of these constraints."""
    return SafetyConfig(
        safe_approach_dist=constraints.keep_out_radius_m,
        fuel_floor=constraints.fuel_floor,
        max_safe_closing_speed=constraints.max_closing_speed_mps,
        max_docking_speed=constraints.max_docking_speed_mps,
        capture_radius=constraints.capture_radius_m,
        capture_speed_fraction=constraints.capture_speed_fraction,
        outer_braking_fraction=constraints.outer_braking_fraction,
    )


def _brake(velocity, limits, mass_kg: float = 1.0, period_s: float = 1.0):
    """Speed-sized braking force anti-parallel to the velocity, clipped to authority.

    Used by ABORT, which stops all relative motion. A single scalar authority
    (the smallest axis limit) keeps the force exactly anti-parallel; its size
    never exceeds what cancels the velocity within one control period.
    """
    limits_arr = np.asarray(limits, dtype=np.float64)
    authority = float(np.min(limits_arr))
    direction = speed_sized_brake(
        np.asarray(velocity, dtype=np.float64), max_accel=authority / float(mass_kg), dt=float(period_s),
    )
    return np.clip(direction * authority, -limits_arr, limits_arr)


def _zero():
    return ActuatorCommand((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))


def _command(force):
    return ActuatorCommand(tuple(float(v) for v in force), (0.0, 0.0, 0.0))


def _state(telemetry):
    return (np.asarray(telemetry.position_m, dtype=np.float64),
            np.asarray(telemetry.velocity_mps, dtype=np.float64))


def _telemetry_usable(telemetry) -> bool:
    try:
        pos, vel = _state(telemetry)
    except (TypeError, ValueError):
        return False
    return pos.shape == (3,) and vel.shape == (3,) and bool(np.all(np.isfinite(pos)) and np.all(np.isfinite(vel)))


def _unsafe(telemetry, accel_mps2, constraints: ConstraintConfig) -> bool:
    pos, vel = _state(telemetry)
    return predict_unsafe(pos, vel, np.asarray(accel_mps2, dtype=np.float64), constraints.control_period_s,
                          safety_config(constraints), max_accel=constraints.authority_mps2)


def closing_unsafe(telemetry, constraints: ConstraintConfig) -> bool:
    """Would coasting for one control period break the closing-speed envelope?"""
    if not _telemetry_usable(telemetry):
        return False
    return _unsafe(telemetry, np.zeros(3), constraints)


def _envelope_brake(telemetry, constraints: ConstraintConfig) -> ActuatorCommand:
    pos, vel = _state(telemetry)
    authority = constraints.authority_mps2
    normalized = envelope_correction(pos, vel, safety_config(constraints), authority, constraints.control_period_s)
    force = normalized * authority * float(constraints.vehicle_mass_kg)
    limits = np.asarray(constraints.max_force_n, dtype=np.float64)
    return _command(np.clip(force, -limits, limits))


def _hold_or_brake(telemetry, constraints, code, reason, event_id) -> FilterResult:
    """Safe output when the command or goal cannot be trusted."""
    if closing_unsafe(telemetry, constraints):
        return FilterResult(_envelope_brake(telemetry, constraints), True, code, reason + "; braking enforced", event_id)
    return FilterResult(_zero(), True, code, reason + "; safe hold enforced", event_id)


def filter_action(goal: GoalSpec, telemetry: Telemetry, commanded: ActuatorCommand, constraints: ConstraintConfig, now_ns: int, event_id: str = "OVR-000000") -> FilterResult:
    validation = validate_goal(goal, constraints, telemetry, now_ns)
    if validation.code in _HOLD_CODES:
        return _hold_or_brake(telemetry, constraints, validation.code, validation.reason, event_id)
    if goal.goal_type is GoalType.ABORT:
        force = _brake(telemetry.velocity_mps, constraints.max_force_n,
                       constraints.vehicle_mass_kg, constraints.control_period_s)
        return FilterResult(_command(force), True, ReasonCode.ABORT_ENFORCED, "ABORT goal enforces braking", event_id)
    if goal.goal_type is GoalType.SAFE_HOLD:
        return _hold_or_brake(telemetry, constraints, ReasonCode.SAFE_HOLD_ENFORCED, "SAFE_HOLD goal enforces zero discretionary thrust", event_id)

    try:
        force = np.asarray(commanded.force_n, dtype=np.float64); torque = np.asarray(commanded.torque_nm, dtype=np.float64)
    except (TypeError, ValueError):
        return _hold_or_brake(telemetry, constraints, ReasonCode.INVALID_VECTOR, "malformed command rejected", event_id)
    if force.shape != (3,) or torque.shape != (3,) or not np.all(np.isfinite(force)) or not np.all(np.isfinite(torque)):
        return _hold_or_brake(telemetry, constraints, ReasonCode.INVALID_VECTOR, "non-finite command rejected", event_id)

    # The goal may lower the authority for this phase of flight, never raise it.
    max_force = np.minimum(np.asarray(constraints.max_force_n), np.abs(np.asarray(goal.max_force_n, dtype=np.float64)))
    max_torque = np.minimum(np.asarray(constraints.max_torque_nm), np.abs(np.asarray(goal.max_torque_nm, dtype=np.float64)))
    clipped_force = np.clip(force, -max_force, max_force)
    clipped_torque = np.clip(torque, -max_torque, max_torque)
    was_clipped = not np.allclose(force, clipped_force) or not np.allclose(torque, clipped_torque)

    accel = clipped_force / float(constraints.vehicle_mass_kg)
    if _unsafe(telemetry, accel, constraints):
        if closing_unsafe(telemetry, constraints):
            return FilterResult(_envelope_brake(telemetry, constraints), True, ReasonCode.CLOSING_SPEED_EXCEEDED,
                                "closing speed above the envelope; braking enforced", event_id)
        return FilterResult(_zero(), True, ReasonCode.CLOSING_SPEED_EXCEEDED,
                            "command would exceed the closing-speed envelope; safe hold enforced", event_id)

    if was_clipped:
        return FilterResult(ActuatorCommand(tuple(float(v) for v in clipped_force), tuple(float(v) for v in clipped_torque)),
                            True, ReasonCode.COMMAND_CLIPPED, "command exceeded actuator authority and was clipped", event_id)
    return FilterResult(commanded, False, ReasonCode.ACCEPTED, "command accepted", "")


def effective_command(command: ActuatorCommand, received_ns, now_ns: int, timeout_s: float) -> ActuatorCommand:
    """The command to filter now: zero if none was received or it is older than the timeout."""
    if command is None or received_ns is None or (now_ns - int(received_ns)) > timeout_s * 1e9:
        return _zero()
    return command
