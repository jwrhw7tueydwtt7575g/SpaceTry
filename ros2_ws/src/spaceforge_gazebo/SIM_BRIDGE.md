# Sim bridge contract

`spaceforge_sim_bridge` translates messages between Gazebo and ROS 2. It makes no decisions.

| ROS 2 topic | Type | Direction | Frame / units | Rate | QoS |
|---|---|---|---|---|---|
| /clock | rosgraph_msgs/msg/Clock | Gazebo -> ROS | simulation time | 100 Hz | clock QoS |
| spaceforge/chaser/odometry | nav_msgs/msg/Odometry | Gazebo -> ROS | target_lvlh -> chaser_base; m, m/s | 50 Hz | reliable, depth 10 |
| spaceforge/chaser/fuel | std_msgs/msg/Float64 | Gazebo -> ROS | fuel fraction [0, 1] | every update | reliable, depth 10 |
| spaceforge/chaser/camera/image_raw | sensor_msgs/msg/Image | Gazebo -> ROS | chaser_camera_optical; rgb8, 640x480 | 10 Hz | sensor data |
| spaceforge/chaser/camera/camera_info | sensor_msgs/msg/CameraInfo | Gazebo -> ROS | intrinsics of the image above | 10 Hz | sensor data |
| spaceforge/chaser/cmd_wrench | geometry_msgs/msg/WrenchStamped | ROS -> Gazebo | target_lvlh; force N | command rate | reliable, depth 10 |

`/clock` is absolute so every node started with `use_sim_time` runs on simulation time. The wrench
force is divided by `chaser_mass_kg` (1 kg) and sent as acceleration to
`/world/leo_orbit/model/chaser/command/accel`. The CW point-mass plugin has no rotational actuator,
so torque is ignored. All forwarded messages keep the Gazebo simulation timestamp.

Parameters: scenario, gz_prefix, ros_prefix, chaser_mass_kg, clock_rate_hz, odometry_rate_hz,
camera_rate_hz, odom_frame, base_frame, camera_frame. Rates are publication caps.
