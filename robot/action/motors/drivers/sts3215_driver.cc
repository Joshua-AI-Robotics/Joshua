#include "robot/action/motors/drivers/sts3215_driver.h"

#include <glog/logging.h>

#include <chrono>
#include <cmath>
#include <limits>
#include <string>
#include <thread>

#include "utils/status_macros.h"

namespace robot::action {

Sts3215Driver::Sts3215Driver(std::shared_ptr<robot::board::BoardChannel> channel,
                             const robot::action::Actuator& action_config)
    : channel_(std::move(channel)), action_config_(action_config) {
  operational_lower_limit_ = action_config.operational_lower_limit();
  operational_upper_limit_ = action_config.operational_upper_limit();
  idle_position_ = action_config.sts3215_config().idle_position();

  id_ = GetId();
  LOG(INFO) << "Sts3215Driver actuator ID: " << id_ << " initialized";
}

absl::Status Sts3215Driver::Init() {
  if (channel_ == nullptr) {
    return absl::Status(absl::StatusCode::kInvalidArgument,
                        "STS3215 driver requires a board channel");
  }
  // Best-effort staging preserves construction on channels that reject targets
  // until torque is enabled. Init must not enable torque; explicit commands
  // still return channel errors to their caller.
  channel_
      ->SetTarget(robot::board::TargetMode::kVelocity, action_config_.sts3215_config().move_speed())
      .IgnoreError();
  return absl::OkStatus();
}

std::string Sts3215Driver::GetId() {
  if (!action_config_.actuator_name().empty()) {
    return "sts3215_driver_" + action_config_.actuator_name();
  }
  return "sts3215_driver_" + std::to_string(action_config_.id());
}

absl::Status Sts3215Driver::SetAction(const robot::action::ActionPacket& action_packet) {
  switch (action_packet.action_type_case()) {
    case robot::action::ActionPacket::kPreset:
      switch (action_packet.preset()) {
        case robot::action::PresetCommand::PRESET_MIDDLE_POSITION:
          return SetMiddlePosition();
        case robot::action::PresetCommand::PRESET_IDLE_POSITION:
          return SetIdlePosition();
        case robot::action::PresetCommand::PRESET_TEARDOWN:
          return Teardown();
        case robot::action::PresetCommand::PRESET_ENABLE_TORQUE:
          return SetTorque(1.0f);
        case robot::action::PresetCommand::PRESET_DISABLE_TORQUE:
          return SetTorque(0.0f);
        default:
          return absl::InvalidArgumentError("Unknown actuator preset: " +
                                            std::to_string(action_packet.preset()));
      }

    case robot::action::ActionPacket::kJoint: {
      auto command = action_packet.joint();
      auto validation = ValidateJointCommand(command, action_config_.actuator_name());
      if (!validation.ok()) return validation;
      // Validate every field before issuing any channel writes.
      if (command.units() == JointCommand::SI && (command.has_velocity() || command.has_effort()))
        return absl::UnimplementedError("STS3215 driver has no SI velocity/effort contract");
      if (command.position_encoding() == JointCommand::POSITION_SI) {
        if (command.has_position()) {
          command.set_position(command.position() * (4096.0 / (2.0 * 3.14159265358979323846)));
          command.set_position_encoding(JointCommand::POSITION_NATIVE);
        }
      } else if (command.position_encoding() != JointCommand::POSITION_NATIVE) {
        return absl::InvalidArgumentError(
            "Driver requires resolved native or SI position encoding");
      }
      if (command.has_effort())
        return absl::UnimplementedError(
            "STS3215 driver has no effort control; use presets for torque enable/disable");
      for (double value : {command.position(), command.velocity(), command.effort()}) {
        if (!std::isfinite(value) || std::abs(value) > std::numeric_limits<float>::max() ||
            (value != 0 && static_cast<float>(value) == 0))
          return absl::OutOfRangeError("STS3215 joint value exceeds native float range");
      }
      if (command.has_position() && (command.position() < operational_lower_limit_ ||
                                     command.position() > operational_upper_limit_))
        return absl::InvalidArgumentError("STS3215 position is outside operational limits");
      if ((command.has_velocity() && command.velocity() < 0) ||
          (command.has_effort() && command.effort() < 0))
        return absl::InvalidArgumentError("STS3215 requires nonnegative native speed and effort");
      if (command.has_velocity()) {
        auto status = SetSpeed(static_cast<float>(command.velocity()));
        if (!status.ok()) return status;
      }
      if (command.has_effort()) {
        auto status = SetTorque(static_cast<float>(command.effort()));
        if (!status.ok()) return status;
      }
      if (command.has_position()) return SetPosition(static_cast<float>(command.position()));
      return absl::OkStatus();
    }
    case robot::action::ActionPacket::ACTION_TYPE_NOT_SET:
    default:
      return absl::InvalidArgumentError("ActionPacket requires joint or preset");
  }
}

absl::Status Sts3215Driver::SetSpeed(float value) {
  if (value < 0.0f) {
    return absl::Status(absl::StatusCode::kInvalidArgument, "STS3215 speed must be non-negative");
  }
  return channel_->SetTarget(robot::board::TargetMode::kVelocity, value);
}

absl::Status Sts3215Driver::SetPosition(float angle) {
  if (angle < operational_lower_limit_ || angle > operational_upper_limit_) {
    return absl::Status(absl::StatusCode::kInvalidArgument,
                        "STS3215 position is outside operational limits");
  }
  return channel_->SetTarget(robot::board::TargetMode::kPosition, angle);
}

// Torque semantics (robot/board/AGENTS.md, defined for the board
// layer in robot/board/interfaces/board_channel.h): STS3215 only has a
// torque-*enable* register, so SetTorque gates Enable/Disable rather than
// staging a TargetMode::kTorque value.
absl::Status Sts3215Driver::SetTorque(float torque) {
  if (torque < 0.0f) {
    return absl::Status(absl::StatusCode::kInvalidArgument, "STS3215 torque must be non-negative");
  }
  if (torque > 0.0f) {
    if (action_config_.sts3215_config().hold_position_on_enable()) {
      return channel_->EnableAtPresentPosition(operational_lower_limit_,
                                               operational_upper_limit_,
                                               action_config_.sts3215_config().move_speed());
    }
    return channel_->Enable();
  }
  return channel_->Disable();
}

absl::Status Sts3215Driver::SetMiddlePosition() {
  const float middle = (operational_lower_limit_ + operational_upper_limit_) / 2.0f;
  return channel_->SetTarget(robot::board::TargetMode::kPosition, middle);
}

absl::Status Sts3215Driver::SetIdlePosition() {
  // Bypasses the operational-limit check in SetPosition(): idle_position is
  // a calibration value that may legitimately sit just outside the
  // teleop-safe operational range (matches the pre-board-layer driver,
  // which wrote it unconditionally).
  return channel_->SetTarget(robot::board::TargetMode::kPosition, idle_position_);
}

absl::Status Sts3215Driver::Teardown() {
  // Slow down and give the servo time to reach idle before cutting torque,
  // so the arm settles instead of going slack mid-move (matches the
  // pre-board-layer driver's teardown sequence).
  ABSL_RETURN_IF_ERROR(SetSpeed(1000.0f));
  ABSL_RETURN_IF_ERROR(SetIdlePosition());
  std::this_thread::sleep_for(std::chrono::milliseconds(2000));
  return SetTorque(0.0f);
}

}  // namespace robot::action
