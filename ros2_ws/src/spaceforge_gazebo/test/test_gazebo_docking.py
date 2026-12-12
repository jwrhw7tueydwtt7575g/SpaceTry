"""Closed-loop docking inside Gazebo, end to end over ROS 2.

docking.launch.py runs Gazebo (CW plugin), the bridge, glideslope guidance,
mission_ctrl with a DOCK goal, and perception on the chaser camera. The chaser
starts 20 m out on R-bar. Passes only if it docks (within 0.5 m, slower than
0.1 m/s) with no pass through the capture sphere at docking speed or faster,
and if perception reports a pose from the rendered camera image.
"""
import math
import os
import shutil
import signal
import subprocess
import time

import pytest

SIM_BUDGET_S = 400.0     # simulation seconds allowed to dock
WALL_BUDGET_S = 420.0    # wall-clock guard for the whole run


def test_glideslope_docks_through_mission_ctrl_in_gazebo():
    if not shutil.which("ros2") or not shutil.which("gz"):
        pytest.skip("ROS 2 Humble and Gazebo Harmonic are unavailable")
    if "spaceforge_gazebo" not in os.environ.get("AMENT_PREFIX_PATH", ""):
        pytest.skip("spaceforge_gazebo is not installed in the sourced ROS workspace")
    import rclpy
    from geometry_msgs.msg import PoseStamped
    from nav_msgs.msg import Odometry
    from rclpy.qos import qos_profile_sensor_data
    from std_msgs.msg import String
    from spaceforge_mvp.env.spacecraft_env import swept_collision

    process = subprocess.Popen(["ros2", "launch", "spaceforge_gazebo", "docking.launch.py", "headless:=true", "rate:=50"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    rclpy.init()
    node = rclpy.create_node("docking_observer")
    state = {"samples": [], "docked_at": None, "collision": False, "poses": [], "events": []}

    def on_odom(msg):
        t = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
        p = (msg.pose.pose.position.x, msg.pose.pose.position.y, msg.pose.pose.position.z)
        v = (msg.twist.twist.linear.x, msg.twist.twist.linear.y, msg.twist.twist.linear.z)
        if state["samples"]:
            t0, p0, v0 = state["samples"][-1]
            dt = t - t0
            if dt > 0 and swept_collision(p0, v0, [(b - a) / dt for a, b in zip(v0, v)], dt, 0.5, 0.1):
                state["collision"] = True
        state["samples"].append((t, p, v))
        if state["docked_at"] is None and math.dist(p, (0, 0, 0)) < 0.5 and math.hypot(*v) < 0.1:
            state["docked_at"] = t

    node.create_subscription(Odometry, "/spaceforge/chaser/odometry", on_odom, 50)
    node.create_subscription(PoseStamped, "/spaceforge/perception/target_pose", lambda m: state["poses"].append(m), qos_profile_sensor_data)
    node.create_subscription(String, "/spaceforge/mission/override_events", lambda m: state["events"].append(m.data), 50)
    try:
        start = time.time()
        while time.time() - start < WALL_BUDGET_S:
            rclpy.spin_once(node, timeout_sec=0.1)
            if state["docked_at"] is not None or state["collision"]:
                break
            if state["samples"] and state["samples"][-1][0] > SIM_BUDGET_S:
                break
            if process.poll() is not None:
                break
        samples = state["samples"]
        assert samples, "no odometry from the docking launch"
        start_range = math.dist(samples[0][1], (0, 0, 0))
        last_t, last_p, last_v = samples[-1]
        summary = (f"start {start_range:.2f} m, last t={last_t:.1f} s range {math.dist(last_p, (0, 0, 0)):.3f} m "
                   f"speed {math.hypot(*last_v):.3f} m/s, {len(state['events'])} filter events")
        assert not state["collision"], "passed through the capture sphere too fast: " + summary
        assert state["docked_at"] is not None, "did not dock: " + summary
        assert start_range > 15.0
        # Perception saw the lit markers: the target is roughly the measured range ahead.
        assert state["poses"], "perception published no target pose from the Gazebo camera"
        first = state["poses"][0].pose.position
        assert 5.0 < first.z < 25.0, (first.x, first.y, first.z)
        print("docked:", summary, f"at t={state['docked_at']:.1f} s; first pose z={first.z:.2f} m")
    finally:
        node.destroy_node()
        rclpy.shutdown()
        os.killpg(process.pid, signal.SIGINT)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
