# Gazebo interfaces

**Frame.** Relative LVLH/Hill frame centred on the target: x radial outward, y along-track, z
orbit-normal; metres and seconds.

**Dynamics.** The plugin owns the chaser state [x, y, z, vx, vy, vz] and propagates
xddot = 3n²x + 2n·vy + ax, yddot = -2n·vx + ay, zddot = -n²z + az with the exact closed-form state
transition matrix, the same as the Python reference implementation in `spaceforge_mvp/core`. It
places the model with a world-pose command each update; Gazebo's own physics does not move it.

**Topics** (prefix `/world/leo_orbit/model/chaser`): `command/accel` in (gz.msgs.Vector3d,
m/s², LVLH), `pose`, `velocity` and `fuel` out (stamped with simulation time).

**Commands** are clamped per axis to `max_accel` (0.1 m/s²), non-finite components are zeroed, and a
command older than `command_timeout` (0.5 s of simulation time) is dropped, so thrust stops when the
controller stops publishing.

**Fuel** follows the Python model: `fuel_rate` (0.001) per unit of normalized thrust
(Σ|a|/max_accel) per second. An empty tank produces no thrust.

**Reset.** A world reset (simulation time running backwards) restores the spawn pose,
`initial_velocity` and `initial_fuel`, and clears the command. SDF parameters: model_name,
topic_prefix, n, max_accel, initial_velocity, command_timeout, fuel_rate, initial_fuel.

**Sensors.** The world loads the Sensors system (ogre2), so the chaser camera renders; the target
carries four lit markers that `spaceforge_perception`'s blob detector finds. The plugin itself only
propagates and publishes state; safety is enforced by `mission_ctrl`.
