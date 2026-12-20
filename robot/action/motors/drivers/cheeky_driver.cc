#include "robot/action/motors/drivers/cheeky_driver.h"

#include <glog/logging.h>

#include <cmath>
#include <limits>
#include <string>
#include <utility>

namespace robot::action {

CheekyDriver::CheekyDriver(std::shared_ptr<robot::board::BoardChannel> channel,
                           const robot::action::Actuator& action_config)
    : channel_(std::move(channel)), action_config_(action_config) {
  deadband_ = action_config_.cheeky_config().deadband();
  id_ = GetId();
  LOG(INFO) << "CheekyDriver actuator ID: " << id_ << " initialized";
}

absl::Status CheekyDriver::Init() {
  if (channel_ == nullptr) {
    return absl::InvalidArgumentError("Cheeky driver requires a board channel");
  }
  if (!std::isfinite(deadband_) || deadband_ < 0.0f) {
    return absl::InvalidArgumentError("Cheeky deadband must be finite and non-negative");
  }
  if (action_config_.cheeky_config().require_explicit_enable()) return absl::OkStatus();
  return channel_->Enable();
}

std::string CheekyDriver::GetId() {
  if (!action_config_.actuator_name().empty()) {
    return "cheeky_driver_" + action_config_.actuator_name();
  }
  return "cheeky_driver_" + std::to_string(action_config_.id());
}

absl::Status CheekyDriver::SetAction(const robot::action::ActionPacket& action_packet) {
  switch (action_packet.action_type_case()) {
    case robot::action::ActionPacket::kPreset:
      switch (action_packet.preset()) {
        case robot::action::PresetCommand::PRESET_TEARDOWN:
          return Teardown();
        case robot::action::PresetCommand::PRESET_ENABLE_TORQUE:
          return SetTorque(1.0f);
        case robot::action::PresetCommand::PRESET_DISABLE_TORQUE:
          return SetTorque(0.0f);
        default:
          return absl::InvalidArgumentError("Unsupported Cheeky launcher preset: " +
                                            std::to_string(action_packet.preset()));
      }

    case robot::action::ActionPacket::kJoint: {
      const auto& command = action_packet.joint();
      auto validation = ValidateJointCommand(command, action_config_.actuator_name());
      if (!validation.ok()) return validation;
      if (command.has_position() || command.has_effort()) {
        return absl::UnimplementedError(
            "Cheeky launcher supports open-loop velocity commands only");
      }
      if (!command.has_velocity()) {
        return absl::InvalidArgumentError("Cheeky launcher requires a velocity field");
      }
      const double velocity = command.velocity();
      if (!std::isfinite(velocity) || std::abs(velocity) > std::numeric_limits<float>::max() ||
          (velocity != 0.0 && static_cast<float>(velocity) == 0.0f)) {
        return absl::OutOfRangeError("Cheeky velocity exceeds float range");
      }
      return SetSpeed(static_cast<float>(velocity));
    }

    case robot::action::ActionPacket::ACTION_TYPE_NOT_SET:
    default:
      return absl::InvalidArgumentError("ActionPacket requires joint or preset");
  }
}

absl::Status CheekyDriver::SetSpeed(float value) {
  if (!std::isfinite(value)) {
    return absl::InvalidArgumentError("Cheeky speed must be finite");
  }
  if (action_config_.motor_type() == MOTOR_CHEEKY_TRIGGER && value < 0.0f) {
    return absl::InvalidArgumentError("Cheeky trigger speed must be non-negative");
  }
  float direction = 0.0f;
  if (value > deadband_) {
    direction = 1.0f;
  } else if (value < -deadband_) {
    direction = -1.0f;
  }
  return channel_->SetTarget(robot::board::TargetMode::kVelocity, direction);
}

absl::Status CheekyDriver::SetPosition(float /*angle*/) {
  return absl::UnimplementedError("Cheeky launcher has no position control");
}

absl::Status CheekyDriver::SetTorque(float torque) {
  if (!std::isfinite(torque) || torque < 0.0f) {
    return absl::InvalidArgumentError("Cheeky torque gate must be finite and non-negative");
  }
  if (torque > 0.0f) {
    return channel_->Enable();
  }
  return channel_->Disable();
}

absl::Status CheekyDriver::Teardown() {
  const auto stop_status = SetSpeed(0.0f);
  const auto disable_status = SetTorque(0.0f);
  if (!disable_status.ok()) return disable_status;
  return stop_status;
}

}  // namespace robot::action
