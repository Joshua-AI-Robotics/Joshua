#pragma once

#include <memory>
#include <string>
#include <vector>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "config/proto/robot.pb.h"
#include "robot/action/interfaces/action_interface.h"
#include "robot/action/motors/drivers/cheeky_driver.h"
#include "robot/action/motors/drivers/stepper_driver.h"
#include "robot/action/motors/drivers/sts3215_driver.h"
#include "robot/board/factory/board_factory.h"
#include "robot/board/factory/board_resolver.h"
#include "robot/board/factory/motor_channel_validation.h"
#include "utils/status_macros.h"

namespace robot::action {
struct MotorImplementation {
  MotorType type;
  const char* support_scope;
  std::unique_ptr<ActionInterface> (*create)(std::shared_ptr<robot::board::BoardChannel>,
                                             const Actuator&);
};
class ActionFactory {
 public:
  static const std::vector<MotorImplementation>& Implementations() {
    static const std::vector<MotorImplementation> entries = {
        {MOTOR_STS3215,
         "installed",
         [](auto channel, const Actuator& config) -> std::unique_ptr<ActionInterface> {
           return std::make_unique<Sts3215Driver>(channel, config);
         }},
        {MOTOR_STEPPER_NEMA17,
         "installed",
         [](auto channel, const Actuator& config) -> std::unique_ptr<ActionInterface> {
           return std::make_unique<StepperDriver>(channel, config);
         }},
        {MOTOR_CHEEKY_AXIS,
         "installed",
         [](auto channel, const Actuator& config) -> std::unique_ptr<ActionInterface> {
           return std::make_unique<CheekyDriver>(channel, config);
         }},
        {MOTOR_CHEEKY_TRIGGER,
         "installed",
         [](auto channel, const Actuator& config) -> std::unique_ptr<ActionInterface> {
           return std::make_unique<CheekyDriver>(channel, config);
         }}};
    return entries;
  }
  // Board-layer factory (robot/board/AGENTS.md): every actuator resolves
  // board_name against `boards`, validates motor_type against the channel's
  // drive, and constructs a motor driver. Callers must pass config.robot().boards()
  // (see ros2/actuator_subscriber.cc).
  static absl::StatusOr<std::unique_ptr<robot::action::ActionInterface>> CreateAction(
      const robot::action::SingleAction& single_action,
      const google::protobuf::RepeatedPtrField<robot::board::Board>& boards) {
    switch (single_action.action_type()) {
      case robot::action::ActionType::ACTUATOR:
        return CreateBoardActuator(single_action.actuator(), boards);
      // TODO: Add other action types here when they are implemented
      // case robot::action::ActionType::GRIPPER:
      // case robot::action::ActionType::END_EFFECTOR:
      default:
        return absl::Status(absl::StatusCode::kInvalidArgument, "Invalid action type.");
    }
  }

  ~ActionFactory() = default;
  ActionFactory(const ActionFactory&) = delete;
  ActionFactory& operator=(const ActionFactory&) = delete;
  ActionFactory(ActionFactory&&) = default;
  ActionFactory& operator=(ActionFactory&&) = default;

 private:
  // Resolution flow per robot/board/AGENTS.md: board_name -> Board
  // config -> ValidateMotorChannel -> BoardFactory -> OpenChannel -> motor
  // driver. The lookup itself lives in board_resolver.h, shared with
  // PerceptionFactory, so both layers resolve a channel the same way and
  // report the same errors. Only the last step -- which driver class --
  // depends on the axis this factory owns.
  static absl::StatusOr<std::unique_ptr<robot::action::ActionInterface>> CreateBoardActuator(
      const robot::action::Actuator& actuator,
      const google::protobuf::RepeatedPtrField<robot::board::Board>& boards) {
    if (actuator.actuator_type() != robot::action::ActuatorType::ACTUATOR_INVALID) {
      return absl::Status(
          absl::StatusCode::kInvalidArgument,
          "Actuator '" + actuator.actuator_name() +
              "' sets deprecated actuator_type; omit it and set motor_type + board_name + "
              "channel (robot/board/AGENTS.md).");
    }
    if (actuator.motor_type() == robot::action::MOTOR_TI_DEMO ||
        actuator.has_am243_ethercat_config()) {
      return absl::InvalidArgumentError(
          "The TI-demo motor/actuator config is retired; configure a supported motor "
          "and a JoshuaWire board instead.");
    }
    if (actuator.motor_type() == robot::action::MotorType::MOTOR_INVALID) {
      return absl::Status(absl::StatusCode::kInvalidArgument,
                          "Actuator '" + actuator.actuator_name() + "' has no motor_type.");
    }
    const std::string owner = "Actuator '" + actuator.actuator_name() + "'";
    ABSL_ASSIGN_OR_RETURN(auto resolved,
                          robot::board::ResolveChannelConfig(
                              boards, owner, actuator.board_name(), actuator.channel()));
    ABSL_RETURN_IF_ERROR(
        robot::board::ValidateMotorChannel(actuator.motor_type(), resolved.channel->drive()));
    if (resolved.board->comm().transport_type() == robot::comm::FRAME_STREAM &&
        actuator.motor_type() == MOTOR_STEPPER_NEMA17 &&
        !actuator.stepper_config().require_explicit_enable())
      return absl::InvalidArgumentError("FRAME_STREAM steppers require explicit enable policy");

    ABSL_ASSIGN_OR_RETURN(auto board, robot::board::BoardFactory::GetOrCreate(*resolved.board));
    ABSL_ASSIGN_OR_RETURN(auto channel, board->OpenChannel(actuator.channel()));

    for (const auto& implementation : Implementations()) {
      if (implementation.type != actuator.motor_type()) continue;
      auto driver = implementation.create(channel, actuator);
      ABSL_RETURN_IF_ERROR(driver->Init());
      return driver;
    }
    return absl::UnimplementedError("Motor type " + MotorType_Name(actuator.motor_type()) +
                                    " has no board-layer driver yet (robot/board/AGENTS.md).");
  }

  ActionFactory() = default;
};
}  // namespace robot::action
