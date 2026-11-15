# SpaceForge mission_ctrl

The safety boundary between whoever proposes goals or commands (a person, the LLM planner, a learned
policy) and the thrusters. Goal types: APPROACH, DOCK, INSPECT, SAFE_HOLD, RETREAT, ABORT.

- **Goals** are validated first (`validation.py`): finite values, timeout within the mission bound,
  closing speed and force limits within the configured ones, fresh telemetry, fuel above the floor.
  APPROACH and INSPECT are standoff goals and may not ask for a distance inside the 5 m keep-out
  radius; only DOCK may.
- **Commands** are then filtered (`filtering.py`) with the same closing-speed envelope as the v2
  filter in `spaceforge_mvp.control.rta`: a braking curve outside 5 m, a taper to 0.05 m/s at
  contact inside it, and a capture-sphere test. A command that would leave the envelope over the
  next control period is replaced by zero thrust, or by a brake if coasting would also leave it.
  A rejected goal never means coasting into the target: it holds, and brakes when needed.
- **Units:** force in newtons on a 1 kg vehicle, 0.1 N per axis by default, which is the simulator's
  0.1 m/s² authority. A goal's `max_force_n` can lower the limit for its phase of flight.
- Every substituted or clipped command is recorded as an `OverrideEvent` with a stable reason code.

The ROS node (`spaceforge-mission-ctrl`) subscribes to `goal` (JSON), `odometry`, `fuel` and
`commanded_wrench`, and publishes `applied_wrench` and `override_events`. Fuel is treated as empty
until the first `fuel` sample arrives, and a commanded wrench older than 0.5 s counts as zero thrust.
Run it with `use_sim_time` under Gazebo (`spaceforge_gazebo/launch/docking.launch.py` does).

No guidance law, policy, planner or perception code lives here; the only imports are the envelope
and brake functions from `spaceforge_mvp`.
