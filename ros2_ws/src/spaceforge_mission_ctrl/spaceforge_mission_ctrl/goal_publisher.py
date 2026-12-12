"""Publish one mission goal (JSON) on ``goal`` once per second.

Repeating keeps late subscribers in sync; mission_ctrl re-validates each copy.
Parameter ``goal_json`` (default: DOCK at the target origin).
"""
import json

from .schema import GoalSpec, GoalType

DEFAULT_GOAL = GoalSpec(GoalType.DOCK, desired_distance_m=0.0, desired_closing_speed_mps=0.05, timeout_s=300.0,
                        goal_id="dock-1")


def main():
    import rclpy
    from rclpy.node import Node
    from std_msgs.msg import String

    class GoalPublisher(Node):
        def __init__(self):
            super().__init__("goal_publisher")
            # An empty value (the launch default) means the default DOCK goal.
            text = self.declare_parameter("goal_json", "").value or json.dumps(DEFAULT_GOAL.to_dict())
            GoalSpec.from_dict(json.loads(text))  # fail at startup on a bad goal, not silently later
            self.msg = String(data=text)
            self.pub = self.create_publisher(String, "goal", 10)
            self.create_timer(1.0, lambda: self.pub.publish(self.msg))

    rclpy.init()
    node = GoalPublisher()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
