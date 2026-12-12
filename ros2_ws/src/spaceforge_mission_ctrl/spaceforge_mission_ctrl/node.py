"""ROS 2 node wrapping MissionController.

Importing this module never requires ROS: goal parsing and command aging live
at module level so the boundary is unit-tested offline.

Topics (relative, so a namespace or remap places them):
  in   goal              std_msgs/String      JSON GoalSpec
  in   odometry          nav_msgs/Odometry    target_lvlh relative state
  in   fuel              std_msgs/Float64     fuel fraction in [0, 1]
  in   commanded_wrench  geometry_msgs/WrenchStamped
  out  applied_wrench    geometry_msgs/WrenchStamped (filtered)
  out  override_events   std_msgs/String      JSON OverrideEvent

Until a fuel sample arrives the fuel is unknown and treated as empty (hold, or
brake if coasting is unsafe); it is never assumed full. A commanded wrench
older than ConstraintConfig.command_timeout_s is treated as zero thrust.
Times come from the node clock, so run with use_sim_time under Gazebo.
"""
import json
from .controller import MissionController
from .filtering import effective_command
from .ros_messages import to_ros_event, to_ros_wrench
from .schema import ConstraintConfig, GoalSpec, Telemetry


def parse_goal_json(text: str) -> GoalSpec:
    """Parse a goal off the wire; raises ValueError on malformed input.

    The node never lets a malformed goal replace the last valid one, so no
    producer (LLM, learned policy or anything else) can crash or bypass the
    boundary with a bad message.
    """
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(f"goal is not valid JSON: {exc}") from exc
    return GoalSpec.from_dict(data)


def fuel_fraction(latest) -> float:
    """Fuel used for validation: the last sample, or 0.0 (empty) when unknown or invalid."""
    try:
        value = float(latest)
    except (TypeError, ValueError):
        return 0.0
    if value != value or not 0.0 <= value <= 1.0:
        return 0.0
    return value


def main():
    try:
        import rclpy
        from rclpy.node import Node
        from geometry_msgs.msg import WrenchStamped
        from nav_msgs.msg import Odometry
        from std_msgs.msg import Float64, String
    except ImportError as exc: raise RuntimeError("ROS 2 geometry_msgs, nav_msgs, and std_msgs are required") from exc
    from .schema import ActuatorCommand

    class MissionCtrlNode(Node):
        def __init__(self):
            super().__init__("mission_ctrl")
            self.controller = MissionController(ConstraintConfig())
            self.goal = None
            self.fuel = None
            self.command = None
            self.command_received_ns = None
            self.applied_pub = self.create_publisher(WrenchStamped, "applied_wrench", 10)
            self.event_pub = self.create_publisher(String, "override_events", 10)
            self.create_subscription(String, "goal", self.on_goal, 10)
            self.create_subscription(Odometry, "odometry", self.on_odom, 10)
            self.create_subscription(Float64, "fuel", self.on_fuel, 10)
            self.create_subscription(WrenchStamped, "commanded_wrench", self.on_command, 10)

        def now_ns(self):
            return self.get_clock().now().nanoseconds

        def on_goal(self, msg):
            try:
                goal = parse_goal_json(msg.data)
                if goal != self.goal:  # goal publishers repeat; log changes only
                    self.get_logger().info(f"mission_ctrl: goal {goal.goal_type.value} accepted for filtering")
                self.goal = goal
            except ValueError:
                # Malformed goal from any producer: keep the last valid goal,
                # never crash, never bypass.
                self.get_logger().warn("mission_ctrl: rejected malformed goal message")

        def on_fuel(self, msg):
            self.fuel = msg.data

        def on_command(self, msg):
            self.command = ActuatorCommand((msg.wrench.force.x, msg.wrench.force.y, msg.wrench.force.z), (msg.wrench.torque.x, msg.wrench.torque.y, msg.wrench.torque.z))
            self.command_received_ns = self.now_ns()

        def on_odom(self, msg):
            if self.goal is None: return
            stamp = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
            now = self.now_ns()
            telemetry = Telemetry((msg.pose.pose.position.x, msg.pose.pose.position.y, msg.pose.pose.position.z), (msg.twist.twist.linear.x, msg.twist.twist.linear.y, msg.twist.twist.linear.z), fuel_fraction(self.fuel), stamp, msg.header.frame_id or "target_lvlh")
            command = effective_command(self.command, self.command_received_ns, now, self.controller.constraints.command_timeout_s)
            result, event = self.controller.step(self.goal, telemetry, command, now)
            self.applied_pub.publish(to_ros_wrench(result.applied, stamp, telemetry.frame_id))
            if event is not None: self.event_pub.publish(to_ros_event(event))

    rclpy.init(); node = MissionCtrlNode(); rclpy.spin(node); node.destroy_node(); rclpy.shutdown()

if __name__ == "__main__": main()
