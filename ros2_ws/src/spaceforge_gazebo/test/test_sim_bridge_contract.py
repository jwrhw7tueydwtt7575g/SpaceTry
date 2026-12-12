from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_bridge_contract_is_mechanical_and_complete():
    source = (ROOT / "src" / "sim_bridge.cpp").read_text()
    docs = (ROOT / "SIM_BRIDGE.md").read_text()
    for token in ("rosgraph_msgs/msg/Clock", "nav_msgs/msg/Odometry", "std_msgs/msg/Float64", "sensor_msgs/msg/Image",
                  "sensor_msgs/msg/CameraInfo", "geometry_msgs/msg/WrenchStamped"):
        assert token in docs, token
    for topic in ('"/clock"', "/chaser/odometry", "/chaser/fuel", "/chaser/camera/image_raw", "/chaser/camera/camera_info",
                  "/chaser/cmd_wrench"):
        assert topic in source, topic
    for word in ("policy", "safety", "llm"):
        assert word not in source.lower()
    assert "header.stamp = stamp" in source
    assert "command/accel" in source


def test_plugin_times_out_commands_and_tracks_fuel():
    plugin = (ROOT / "src" / "cw_dynamics_system.cpp").read_text()
    world = (ROOT / "worlds" / "leo_orbit.sdf").read_text()
    assert "commandTimeout" in plugin and "<command_timeout>" in world
    assert "fuelPub" in plugin and "<fuel_rate>" in world
    assert "gz-sim-sensors-system" in world  # without it the camera never renders
