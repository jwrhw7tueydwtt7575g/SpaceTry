# mission_ctrl safety contract

mission_ctrl owns the final actuator command. Nothing that proposes goals or commands is trusted.

**Goals.** Types: APPROACH, DOCK, INSPECT, SAFE_HOLD, RETREAT, ABORT. Each has a finite target
position (target_lvlh, m), desired distance (m), desired closing speed (m/s), timeout (s), and force
and torque limits (N, N m). APPROACH and INSPECT may not request a distance inside the keep-out
radius; DOCK may. Goals arrive as JSON through `GoalSpec.from_dict`, which raises ValueError on
unknown types or non-finite values; the node keeps the last valid goal and never crashes on bad input.

**Telemetry.** Relative position and velocity in target_lvlh, fuel fraction, and a source timestamp.
A sample older than `stale_telemetry_timeout_s` (or from the future beyond it) is unsafe. Unknown fuel
is empty.

**Filter.** In order:
1. Validation failures, SAFE_HOLD, fuel below the floor and stale telemetry hold (zero thrust), or
   brake if coasting for one control period would leave the envelope.
2. ABORT brakes: deceleration anti-parallel to the velocity, sized so it cannot reverse the vehicle
   (`spaceforge_mvp.control.rta.speed_sized_brake`).
3. Commands are clipped to the smaller of the configured and goal force limits.
4. The clipped command's next period is predicted (8 samples). Leaving the closing-speed envelope
   (`spaceforge_mvp.safety.mission_safety.closing_speed_limit`, braking curve outside the keep-out
   radius) or crossing the capture sphere at docking speed or faster replaces it with zero thrust,
   or with `envelope_correction` braking when coasting is also unsafe.

**Commands** older than `command_timeout_s` (0.5 s) are zero thrust.

Every substituted or clipped command emits one OverrideEvent with a stable reason code. The output
is a force/torque command in SI units.
