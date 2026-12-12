"""Closed-loop docking in Gazebo: guidance -> mission_ctrl -> thrusters, with perception watching.

    ros2 launch spaceforge_gazebo docking.launch.py headless:=true rate:=50

  sim_bridge     /spaceforge/chaser/{odometry,fuel,camera/*}  <-  Gazebo CW plugin
  glideslope     odometry -> /spaceforge/guidance/wrench      (a request, not a thrust)
  mission_ctrl   goal + odometry + fuel + request -> /spaceforge/chaser/cmd_wrench
  goal           DOCK goal on /spaceforge/mission/goal, once per second
                 (goal_json:='{"goal_type": "SAFE_HOLD", "timeout_s": 60}' sends another GoalSpec)
  perception     camera -> /spaceforge/perception/target_pose (perception:=false to skip)

Every node runs on simulation time (/clock from the bridge).
"""
import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from ament_index_python.packages import get_package_share_directory

ODOM = "/spaceforge/chaser/odometry"


def generate_launch_description():
    share = get_package_share_directory("spaceforge_gazebo")
    sim_time = {"use_sim_time": True}
    return LaunchDescription([
        DeclareLaunchArgument("headless", default_value="true"),
        DeclareLaunchArgument("rate", default_value="50"),
        DeclareLaunchArgument("perception", default_value="true"),
        DeclareLaunchArgument("goal_json", default_value="", description="GoalSpec JSON; empty means DOCK"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(share, "launch", "leo_orbit.launch.py")),
            launch_arguments={"headless": LaunchConfiguration("headless"), "rate": LaunchConfiguration("rate")}.items()),
        Node(package="spaceforge_rl_env", executable="spaceforge-glideslope", name="glideslope", output="screen",
             parameters=[sim_time], remappings=[("odometry", ODOM), ("commanded_wrench", "/spaceforge/guidance/wrench")]),
        Node(package="spaceforge_mission_ctrl", executable="spaceforge-mission-ctrl", name="mission_ctrl", output="screen",
             parameters=[sim_time], remappings=[
                 ("odometry", ODOM), ("fuel", "/spaceforge/chaser/fuel"),
                 ("commanded_wrench", "/spaceforge/guidance/wrench"), ("applied_wrench", "/spaceforge/chaser/cmd_wrench"),
                 ("goal", "/spaceforge/mission/goal"), ("override_events", "/spaceforge/mission/override_events")]),
        Node(package="spaceforge_mission_ctrl", executable="spaceforge-goal", name="goal", output="screen",
             parameters=[sim_time, {"goal_json": ParameterValue(LaunchConfiguration("goal_json"), value_type=str)}],
             remappings=[("goal", "/spaceforge/mission/goal")]),
        Node(package="spaceforge_perception", executable="spaceforge-perception", name="perception", output="screen",
             condition=IfCondition(LaunchConfiguration("perception")),
             parameters=[sim_time, {"max_image_age_ms": 1000.0}], remappings=[
                 ("image", "/spaceforge/chaser/camera/image_raw"), ("camera_info", "/spaceforge/chaser/camera/camera_info"),
                 ("target_pose", "/spaceforge/perception/target_pose"), ("detections", "/spaceforge/perception/detections"),
                 ("debris", "/spaceforge/perception/debris"), ("status", "/spaceforge/perception/status")]),
    ])
