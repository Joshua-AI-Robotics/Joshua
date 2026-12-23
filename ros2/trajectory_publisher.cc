#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <exception>
#include <limits>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "config/proto/config.pb.h"
#include "rclcpp/rclcpp.hpp"
#include "robot/action/proto/action_packet.pb.h"
#include "ros2/node_runner.h"
#include "ros2/proto/node.pb.h"
#include "ros2/proto/ros2_data_type.pb.h"
#include "ros2/utils/packet_parser.h"
#include "ros2/utils/qos_setting.h"
#include "ros2/utils/robot_time_conversion.h"
#include "sensor_msgs/msg/joint_state.hpp"
#include "std_msgs/msg/float32.hpp"

class TrajectoryPublisher : public rclcpp::Node {
 public:
  TrajectoryPublisher(const std::string& node_name, int node_id, const config::Config& config)
      : Node(node_name) {
    for (const auto& single : config.robot().trajectories().single_trajectories()) {
      const auto& node = single.node();
      if (node.node_type() != ros2::node::TRAJECTORY_PUBLISHER ||
          node.id() != static_cast<uint32_t>(node_id)) {
        continue;
      }
      std::map<std::string, ros2::data_type::Ros2DataType> types;
      for (const auto& publisher : node.publishers()) {
        if (publisher.ros2_data_type() != ros2::data_type::FLOAT32 &&
            publisher.ros2_data_type() != ros2::data_type::JOINT_STATE) {
          throw std::invalid_argument("Unsupported trajectory message type: " + publisher.topic());
        }
        const auto [it, inserted] = types.emplace(publisher.topic(), publisher.ros2_data_type());
        if (!inserted && it->second != publisher.ros2_data_type()) {
          throw std::invalid_argument("Conflicting trajectory types for " + publisher.topic());
        }
      }
      for (const auto& waypoint : single.trajectory().waypoints()) {
        const double seconds = waypoint.timestamp_sec();
        // Stay within the duration representation used by ROS wall timers.
        const double max_seconds =
            std::chrono::duration<double>(std::chrono::nanoseconds::max() / 2).count();
        if (!std::isfinite(seconds) || seconds < 0 || seconds > max_seconds ||
            waypoint.topic().empty()) {
          throw std::invalid_argument(
              "Trajectory requires a finite, nonnegative timestamp "
              "within the timer range and a nonempty topic");
        }
        const auto& topic = waypoint.topic();
        const bool joint_state =
            types.count(topic) && types.at(topic) == ros2::data_type::JOINT_STATE;
        auto& pub = publishers_[topic];
        if ((joint_state && pub.scalar) || (!joint_state && pub.joint)) {
          throw std::invalid_argument("Conflicting trajectory types for " + topic);
        }
        Waypoint point{};
        point.seconds = seconds;
        point.topic = topic;
        if (joint_state) {
          point.joint = JointMessage(waypoint.action());
          point.stamp_on_publish = waypoint.action().timestamp() == 0;
          if (!pub.joint)
            pub.joint = create_publisher<JointState>(
                topic, ros2_utils::CreateQosSetting(node.qos_setting()));
        } else {
          point.scalar.data = ScalarValue(waypoint.action(), topic);
          if (!pub.scalar)
            pub.scalar =
                create_publisher<Float32>(topic, ros2_utils::CreateQosSetting(node.qos_setting()));
        }
        waypoints_.push_back(std::move(point));
      }
    }
    if (waypoints_.empty()) {
      throw std::invalid_argument("No trajectory waypoints for node_id " + std::to_string(node_id));
    }
    // Preserve config order for simultaneous waypoints, including across entries.
    std::stable_sort(waypoints_.begin(),
                     waypoints_.end(),
                     [](const Waypoint& a, const Waypoint& b) { return a.seconds < b.seconds; });
    if (waypoints_.back().seconds <= 0) {
      throw std::invalid_argument("A repeating trajectory must have positive duration");
    }
    timer_ = create_wall_timer(std::chrono::seconds(1), [this]() { WaitForSubscribers(); });
  }

 private:
  using Clock = std::chrono::steady_clock;
  using Float32 = std_msgs::msg::Float32;
  using JointState = sensor_msgs::msg::JointState;
  struct Publishers {
    rclcpp::Publisher<Float32>::SharedPtr scalar;
    rclcpp::Publisher<JointState>::SharedPtr joint;
  };
  struct Waypoint {
    double seconds;
    std::string topic;
    Float32 scalar;
    JointState joint;
    bool stamp_on_publish;
  };

  static float ScalarValue(const robot::action::ActionPacket& action, const std::string& topic) {
    const auto& joint = action.joint();
    // Use the subscriber's topic mapping, including speed, torque and dc aliases.
    const auto expected = ros2_utils::ActionPacketFromFloat(0, topic);
    if (!expected.ok() || expected->joint().joint_name() != joint.joint_name() ||
        joint.units() != robot::action::JointCommand::NATIVE ||
        joint.position_encoding() != robot::action::JointCommand::POSITION_NATIVE ||
        expected->joint().has_position() != joint.has_position() ||
        expected->joint().has_velocity() != joint.has_velocity() ||
        expected->joint().has_effort() != joint.has_effort()) {
      throw std::invalid_argument("FLOAT32 requires a single native command matching " + topic);
    }
    const double value = joint.has_position()   ? joint.position()
                         : joint.has_velocity() ? joint.velocity()
                                                : joint.effort();
    if (!std::isfinite(value) || std::abs(value) > std::numeric_limits<float>::max())
      throw std::invalid_argument("Invalid FLOAT32 value for " + topic);
    return static_cast<float>(value);
  }

  static JointState JointMessage(const robot::action::ActionPacket& action) {
    const auto& joint = action.joint();
    if (joint.joint_name().empty() ||
        !(joint.has_position() || joint.has_velocity() || joint.has_effort()) ||
        (joint.has_position() &&
         joint.position_encoding() != robot::action::JointCommand::POSITION_SI) ||
        ((joint.has_velocity() || joint.has_effort()) &&
         joint.units() != robot::action::JointCommand::SI) ||
        !std::isfinite(joint.position()) || !std::isfinite(joint.velocity()) ||
        !std::isfinite(joint.effort())) {
      throw std::invalid_argument("JointState requires a named joint with finite SI values");
    }
    JointState message;
    message.name.push_back(joint.joint_name());
    message.header.frame_id = joint.frame_id();
    if (joint.has_position()) message.position.push_back(joint.position());
    if (joint.has_velocity()) message.velocity.push_back(joint.velocity());
    if (joint.has_effort()) message.effort.push_back(joint.effort());
    if (action.timestamp() != 0) {
      auto stamp = ros2_utils::ToRosTimestamp(action.timestamp());
      if (!stamp.ok()) throw std::invalid_argument(stamp.status().ToString());
      message.header.stamp = *stamp;
    }
    return message;
  }

  void WaitForSubscribers() {
    for (const auto& [topic, publisher] : publishers_) {
      if ((publisher.scalar ? publisher.scalar->get_subscription_count()
                            : publisher.joint->get_subscription_count()) == 0) {
        RCLCPP_INFO(get_logger(), "Waiting for subscribers on '%s'...", topic.c_str());
        return;
      }
    }
    timer_->cancel();
    loop_start_ = Clock::now();
    RCLCPP_INFO(get_logger(),
                "Starting trajectory: %zu waypoints, %.3fs per loop",
                waypoints_.size(),
                waypoints_.back().seconds);
    PublishDueWaypoints();
  }

  void PublishDueWaypoints() {
    timer_->cancel();
    const double elapsed = std::chrono::duration<double>(Clock::now() - loop_start_).count();
    while (next_ < waypoints_.size() && waypoints_[next_].seconds <= elapsed) {
      auto& waypoint = waypoints_[next_++];
      const auto& pub = publishers_.at(waypoint.topic);
      if (pub.joint) {
        if (waypoint.stamp_on_publish) waypoint.joint.header.stamp = now();
        pub.joint->publish(waypoint.joint);
      } else {
        pub.scalar->publish(waypoint.scalar);
      }
    }
    if (next_ == waypoints_.size()) {
      next_ = 0;
      loop_start_ = Clock::now();
    }
    const double remaining = waypoints_[next_].seconds -
                             std::chrono::duration<double>(Clock::now() - loop_start_).count();
    const auto delay = std::max(
        std::chrono::nanoseconds(1),
        std::chrono::ceil<std::chrono::nanoseconds>(std::chrono::duration<double>(remaining)));
    // A short callback lets the executor process shutdown between waypoints.
    timer_ = create_wall_timer(delay, [this]() { PublishDueWaypoints(); });
  }

  std::vector<Waypoint> waypoints_;
  std::map<std::string, Publishers> publishers_;
  rclcpp::TimerBase::SharedPtr timer_;
  Clock::time_point loop_start_;
  size_t next_ = 0;
};

#ifndef JOSHUA_NODE_TEST
int main(int argc, char* argv[]) {
  try {
    return ros2_utils::RunNode<TrajectoryPublisher>(argc, argv, "trajectory_publisher");
  } catch (const std::exception& error) {
    RCLCPP_ERROR(rclcpp::get_logger("trajectory_publisher"), "%s", error.what());
    if (rclcpp::ok()) rclcpp::shutdown();
    return 1;
  }
}
#else
std::shared_ptr<rclcpp::Node> MakeTrajectoryPublisher(const std::string& name,
                                                      int node_id,
                                                      const config::Config& config) {
  return std::make_shared<TrajectoryPublisher>(name, node_id, config);
}
#endif
