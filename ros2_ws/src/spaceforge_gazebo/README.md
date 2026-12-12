# spaceforge_gazebo

Gazebo Harmonic world (`worlds/leo_orbit.sdf`): a target with four lit markers, and a chaser with a
camera that starts 20 m out on R-bar. A C++ system plugin propagates the chaser with the exact CW
state transition matrix and models fuel and a command timeout. `spaceforge_sim_bridge` connects it
to ROS 2.

```bash
ros2 launch spaceforge_gazebo leo_orbit.launch.py headless:=true             # world + bridge
ros2 launch spaceforge_gazebo docking.launch.py headless:=true rate:=50      # closed-loop docking
```

`docking.launch.py` adds glideslope guidance, `mission_ctrl` with a DOCK goal, and perception on the
camera. `rate` is Gazebo's update rate; with the 0.1 s physics step, 10 is real time.

Live tests (run by `colcon test` on the `ros` CI job):
- `test_sim_bridge_integration`: clock, fuel, command response and the command timeout.
- `test_gazebo_docking`: the chaser docks through mission_ctrl without a fast pass through the
  capture sphere, and perception reports a pose from the rendered image.

Topic details: `INTERFACES.md` (Gazebo side) and `SIM_BRIDGE.md` (ROS side).
