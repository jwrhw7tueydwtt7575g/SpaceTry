"""ROS 2 topics as schema envelopes for the bridge (used by ``spaceforge-observability --ros``).

ROS is imported lazily; offline replay and the default tests never touch it.
Subscribed topics (relative names, remap as needed): odometry, commanded_wrench,
applied_wrench, fuel, target_pose, override_events (mission_ctrl JSON) and
status (perception JSON).
"""
import json

from .bridge import TelemetryBridge
from .schema import make_envelope


def _stamp_ns(header) -> int:
    return int(header.stamp.sec) * 1_000_000_000 + int(header.stamp.nanosec)


def odometry_from_msg(msg) -> dict:
    return make_envelope("odometry", {
        "position_m": (float(msg.pose.pose.position.x), float(msg.pose.pose.position.y),
                       float(msg.pose.pose.position.z)),
        "velocity_mps": (float(msg.twist.twist.linear.x), float(msg.twist.twist.linear.y),
                         float(msg.twist.twist.linear.z))},
        _stamp_ns(msg.header), msg.header.frame_id or "target_lvlh")


def wrench_envelope(stream: str, msg, override=None) -> dict:
    if stream not in ("commanded", "applied_command"):
        raise ValueError(f"not a wrench stream: {stream}")
    payload = {"force_n": (float(msg.wrench.force.x), float(msg.wrench.force.y), float(msg.wrench.force.z)),
               "torque_nm": (float(msg.wrench.torque.x), float(msg.wrench.torque.y), float(msg.wrench.torque.z))}
    if stream == "applied_command":
        payload["override"] = override
    return make_envelope(stream, payload, _stamp_ns(msg.header), msg.header.frame_id or "target_lvlh")


def pose_envelope(msg) -> dict:
    return make_envelope("target_pose", {
        "translation_m": (float(msg.pose.position.x), float(msg.pose.position.y), float(msg.pose.position.z)),
        "quaternion_xyzw": (float(msg.pose.orientation.x), float(msg.pose.orientation.y),
                            float(msg.pose.orientation.z), float(msg.pose.orientation.w)),
        "confidence": 1.0}, _stamp_ns(msg.header), msg.header.frame_id or "camera_optical_frame")


def safety_event_envelope(text: str, stamp_ns: int) -> dict:
    """mission_ctrl OverrideEvent JSON -> safety_event envelope (raises ValueError on bad JSON)."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("override event must be a JSON object")
    return make_envelope("safety_event", {
        "event_id": str(data.get("event_id", "")), "goal_type": str(data.get("goal_type", "")),
        "reason_code": str(data.get("reason_code", "")), "reason": str(data.get("reason", "")),
        "commanded_force_n": tuple(data.get("commanded_force_n", (0, 0, 0))),
        "applied_force_n": tuple(data.get("applied_force_n", (0, 0, 0)))}, int(data.get("stamp_ns", stamp_ns)))


def make_source_node(bridge: TelemetryBridge):
    """A ROS node that forwards every SpaceForge topic into ``bridge``. Needs a sourced ROS 2."""
    from rclpy.node import Node
    from geometry_msgs.msg import PoseStamped, WrenchStamped
    from nav_msgs.msg import Odometry
    from std_msgs.msg import Float64, String

    class ObservabilitySource(Node):
        def __init__(self):
            super().__init__("observability_source")
            self.create_subscription(Odometry, "odometry", lambda m: self._ingest(odometry_from_msg(m)), 10)
            self.create_subscription(WrenchStamped, "commanded_wrench", lambda m: self._ingest(wrench_envelope("commanded", m)), 10)
            self.create_subscription(WrenchStamped, "applied_wrench", lambda m: self._ingest(wrench_envelope("applied_command", m)), 10)
            self.create_subscription(Float64, "fuel", self.on_fuel, 10)
            self.create_subscription(PoseStamped, "target_pose", lambda m: self._ingest(pose_envelope(m)), 10)
            self.create_subscription(String, "override_events", self.on_event, 10)
            self.create_subscription(String, "status", self.on_status, 10)

        def _now(self) -> int:
            return max(0, int(self.get_clock().now().nanoseconds))

        def _ingest(self, envelope):
            ok, reason = bridge.ingest(envelope)
            if not ok:
                self.get_logger().warn(f"observability: dropped invalid envelope: {reason}")

        def on_fuel(self, msg):
            value = float(msg.data)
            if 0.0 <= value <= 1.0:
                self._ingest(make_envelope("fuel", {"fraction": value}, self._now()))

        def on_event(self, msg):
            try:
                self._ingest(safety_event_envelope(msg.data, self._now()))
            except (ValueError, TypeError):
                self.get_logger().warn("observability: unreadable override event")

        def on_status(self, msg):
            self._ingest(make_envelope("llm_trace", {"trace_id": "perception-status", "status": str(msg.data)[:200],
                                                     "provider": "ros_topic"}, self._now()))

    return ObservabilitySource()
