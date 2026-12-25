// ROS 2 <-> Gazebo transport for the SpaceForge world. Message translation
// only; every decision is made by the ROS nodes on either side.
//
//   /clock                                  rosgraph_msgs/Clock      Gazebo -> ROS (for use_sim_time)
//   <ros_prefix>/chaser/odometry            nav_msgs/Odometry        Gazebo -> ROS
//   <ros_prefix>/chaser/fuel                std_msgs/Float64         Gazebo -> ROS
//   <ros_prefix>/chaser/camera/image_raw    sensor_msgs/Image        Gazebo -> ROS
//   <ros_prefix>/chaser/camera/camera_info  sensor_msgs/CameraInfo   Gazebo -> ROS
//   <ros_prefix>/chaser/cmd_wrench          geometry_msgs/WrenchStamped  ROS -> Gazebo (force / mass = m/s^2)
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <gz/msgs/camera_info.pb.h>
#include <gz/msgs/clock.pb.h>
#include <gz/msgs/double.pb.h>
#include <gz/msgs/image.pb.h>
#include <gz/msgs/pose.pb.h>
#include <gz/msgs/vector3d.pb.h>
#include <gz/transport/Node.hh>
#include <geometry_msgs/msg/wrench_stamped.hpp>
#include <nav_msgs/msg/odometry.hpp>
#include <rclcpp/rclcpp.hpp>
#include <rosgraph_msgs/msg/clock.hpp>
#include <sensor_msgs/msg/camera_info.hpp>
#include <sensor_msgs/msg/image.hpp>
#include <std_msgs/msg/float64.hpp>

namespace spaceforge_gazebo {
class SimBridge final : public rclcpp::Node {
 public:
  SimBridge() : Node("sim_bridge") {
    scenario_ = declare_parameter<std::string>("scenario", "leo_orbit");
    // use_sim_time is declared by rclcpp itself; re-declaring it throws
    // ParameterAlreadyDeclaredException at startup. Launch sets it.
    gz_prefix_ = declare_parameter<std::string>("gz_prefix", "/world/leo_orbit");
    ros_prefix_ = declare_parameter<std::string>("ros_prefix", "spaceforge");
    mass_kg_ = declare_parameter<double>("chaser_mass_kg", 1.0);
    odom_frame_ = declare_parameter<std::string>("odom_frame", "target_lvlh");
    base_frame_ = declare_parameter<std::string>("base_frame", "chaser_base");
    camera_frame_ = declare_parameter<std::string>("camera_frame", "chaser_camera_optical");
    clock_rate_ = declare_parameter<double>("clock_rate_hz", 100.0);
    odom_rate_ = declare_parameter<double>("odometry_rate_hz", 50.0);
    camera_rate_ = declare_parameter<double>("camera_rate_hz", 10.0);
    auto sensor_qos = rclcpp::SensorDataQoS();
    clock_pub_ = create_publisher<rosgraph_msgs::msg::Clock>("/clock", rclcpp::ClockQoS());
    odom_pub_ = create_publisher<nav_msgs::msg::Odometry>(ros_prefix_ + "/chaser/odometry", rclcpp::QoS(10).reliable());
    fuel_pub_ = create_publisher<std_msgs::msg::Float64>(ros_prefix_ + "/chaser/fuel", rclcpp::QoS(10).reliable());
    camera_pub_ = create_publisher<sensor_msgs::msg::Image>(ros_prefix_ + "/chaser/camera/image_raw", sensor_qos);
    camera_info_pub_ = create_publisher<sensor_msgs::msg::CameraInfo>(ros_prefix_ + "/chaser/camera/camera_info", sensor_qos);
    command_sub_ = create_subscription<geometry_msgs::msg::WrenchStamped>(
      ros_prefix_ + "/chaser/cmd_wrench", rclcpp::QoS(10).reliable(),
      [this](geometry_msgs::msg::WrenchStamped::ConstSharedPtr msg) { this->onWrench(*msg); });
    command_pub_ = gz_node_.Advertise<gz::msgs::Vector3d>(gz_prefix_ + "/model/chaser/command/accel");
    gz_node_.Subscribe(gz_prefix_ + "/clock", &SimBridge::onClock, this);
    gz_node_.Subscribe(gz_prefix_ + "/model/chaser/pose", &SimBridge::onPose, this);
    gz_node_.Subscribe(gz_prefix_ + "/model/chaser/velocity", &SimBridge::onVelocity, this);
    gz_node_.Subscribe(gz_prefix_ + "/model/chaser/fuel", &SimBridge::onFuel, this);
    gz_node_.Subscribe(gz_prefix_ + "/model/chaser/camera/image", &SimBridge::onImage, this);
    gz_node_.Subscribe(gz_prefix_ + "/model/chaser/camera/camera_info", &SimBridge::onCameraInfo, this);
  }

 private:
  static builtin_interfaces::msg::Time rosTime(const gz::msgs::Time &t) {
    builtin_interfaces::msg::Time out;
    out.sec = static_cast<int32_t>(t.sec());
    out.nanosec = static_cast<uint32_t>(t.nsec());
    return out;
  }
  static int64_t ns(const builtin_interfaces::msg::Time &t) {
    return static_cast<int64_t>(t.sec) * 1000000000LL + t.nanosec;
  }
  bool due(int64_t stamp, int64_t &last, double hz) {
    if (stamp < last) last = -1;  // world reset: simulation time ran backwards
    if (hz <= 0.0 || last < 0 || stamp - last >= static_cast<int64_t>(1e9 / hz)) { last = stamp; return true; }
    return false;
  }
  void onClock(const gz::msgs::Clock &msg) {
    const auto stamp = rosTime(msg.sim());
    if (!due(ns(stamp), last_clock_ns_, clock_rate_)) return;
    rosgraph_msgs::msg::Clock out; out.clock = stamp; clock_pub_->publish(out);
  }
  void onPose(const gz::msgs::Pose &msg) {
    const auto stamp = rosTime(msg.header().stamp());
    if (!due(ns(stamp), last_odom_ns_, odom_rate_)) return;
    nav_msgs::msg::Odometry out; out.header.stamp = stamp; out.header.frame_id = odom_frame_; out.child_frame_id = base_frame_;
    out.pose.pose.position.x = msg.position().x(); out.pose.pose.position.y = msg.position().y(); out.pose.pose.position.z = msg.position().z();
    out.pose.pose.orientation.x = msg.orientation().x(); out.pose.pose.orientation.y = msg.orientation().y();
    out.pose.pose.orientation.z = msg.orientation().z(); out.pose.pose.orientation.w = msg.orientation().w();
    {
      std::lock_guard<std::mutex> lock(mutex_);
      out.twist.twist.linear.x = last_velocity_.x(); out.twist.twist.linear.y = last_velocity_.y(); out.twist.twist.linear.z = last_velocity_.z();
    }
    odom_pub_->publish(out);
  }
  void onVelocity(const gz::msgs::Vector3d &msg) { std::lock_guard<std::mutex> lock(mutex_); last_velocity_ = msg; }
  void onFuel(const gz::msgs::Double &msg) {
    std_msgs::msg::Float64 out; out.data = msg.data(); fuel_pub_->publish(out);
  }
  void onImage(const gz::msgs::Image &msg) {
    const auto stamp = rosTime(msg.header().stamp());
    if (!due(ns(stamp), last_camera_ns_, camera_rate_)) return;
    sensor_msgs::msg::Image out; out.header.stamp = stamp; out.header.frame_id = camera_frame_;
    out.width = msg.width(); out.height = msg.height(); out.encoding = "rgb8"; out.step = msg.width() * 3;
    out.data.assign(msg.data().begin(), msg.data().end());
    camera_pub_->publish(out);
  }
  void onCameraInfo(const gz::msgs::CameraInfo &msg) {
    sensor_msgs::msg::CameraInfo out; out.header.stamp = rosTime(msg.header().stamp()); out.header.frame_id = camera_frame_;
    out.width = msg.width(); out.height = msg.height(); out.distortion_model = "plumb_bob";
    for (int i = 0; i < 9 && i < msg.intrinsics().k_size(); ++i) out.k[i] = msg.intrinsics().k(i);
    out.d.assign(5, 0.0);
    for (int i = 0; i < 5 && i < msg.distortion().k_size(); ++i) out.d[i] = msg.distortion().k(i);
    for (int i = 0; i < 12 && i < msg.projection().p_size(); ++i) out.p[i] = msg.projection().p(i);
    out.r[0] = out.r[4] = out.r[8] = 1.0;
    camera_info_pub_->publish(out);
  }
  void onWrench(const geometry_msgs::msg::WrenchStamped &msg) {
    gz::msgs::Vector3d command;
    command.set_x(msg.wrench.force.x / mass_kg_); command.set_y(msg.wrench.force.y / mass_kg_); command.set_z(msg.wrench.force.z / mass_kg_);
    command_pub_.Publish(command);
  }
  gz::transport::Node::Publisher command_pub_;
  std::mutex mutex_;
  std::string scenario_, gz_prefix_, ros_prefix_, odom_frame_, base_frame_, camera_frame_;
  double mass_kg_, clock_rate_, odom_rate_, camera_rate_;
  int64_t last_clock_ns_{-1}, last_odom_ns_{-1}, last_camera_ns_{-1};
  gz::msgs::Vector3d last_velocity_;
  rclcpp::Publisher<rosgraph_msgs::msg::Clock>::SharedPtr clock_pub_;
  rclcpp::Publisher<nav_msgs::msg::Odometry>::SharedPtr odom_pub_;
  rclcpp::Publisher<std_msgs::msg::Float64>::SharedPtr fuel_pub_;
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr camera_pub_;
  rclcpp::Publisher<sensor_msgs::msg::CameraInfo>::SharedPtr camera_info_pub_;
  rclcpp::Subscription<geometry_msgs::msg::WrenchStamped>::SharedPtr command_sub_;
  // Destroy transport first so callbacks stop before their dependencies disappear.
  gz::transport::Node gz_node_;
};
}

int main(int argc, char **argv) { rclcpp::init(argc, argv); rclcpp::spin(std::make_shared<spaceforge_gazebo::SimBridge>()); rclcpp::shutdown(); return 0; }
