"""ROS 2 glideslope guidance: odometry in, commanded wrench out.

The guidance law is spaceforge_mvp.control.glideslope.glideslope_action; its
normalized command is converted to newtons with the default force limit (0.1 N
per unit on 1 kg). The output is a *request*: route it through mission_ctrl
(commanded_wrench -> applied_wrench) before it reaches the thrusters.

Topics: odometry (nav_msgs/Odometry) in, commanded_wrench (WrenchStamped) out.
"""
import numpy as np

from spaceforge_mvp.config import DEFAULT_FORCE_LIMIT_N
from spaceforge_mvp.control.glideslope import glideslope_action


def wrench_for_state(position, velocity, force_limit_n: float = DEFAULT_FORCE_LIMIT_N) -> np.ndarray:
    """Glideslope command for this relative state, in newtons."""
    return glideslope_action(np.asarray(position, dtype=float), np.asarray(velocity, dtype=float)) * float(force_limit_n)


def main():
    import rclpy
    from rclpy.node import Node
    from geometry_msgs.msg import WrenchStamped
    from nav_msgs.msg import Odometry

    class GlideslopeNode(Node):
        def __init__(self):
            super().__init__("glideslope_guidance")
            self.force_limit = float(self.declare_parameter("force_limit_n", DEFAULT_FORCE_LIMIT_N).value)
            self.pub = self.create_publisher(WrenchStamped, "commanded_wrench", 10)
            self.create_subscription(Odometry, "odometry", self.on_odom, 10)

        def on_odom(self, msg):
            p, v = msg.pose.pose.position, msg.twist.twist.linear
            force = wrench_for_state((p.x, p.y, p.z), (v.x, v.y, v.z), self.force_limit)
            out = WrenchStamped()
            out.header = msg.header
            out.wrench.force.x, out.wrench.force.y, out.wrench.force.z = (float(f) for f in force)
            self.pub.publish(out)

    rclpy.init()
    node = GlideslopeNode()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
