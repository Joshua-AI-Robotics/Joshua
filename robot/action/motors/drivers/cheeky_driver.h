#pragma once

#include <memory>
#include <string>

#include "absl/status/status.h"
#include "config/proto/robot.pb.h"
#include "robot/action/interfaces/actuator_interface.h"
#include "robot/board/interfaces/board_channel.h"

namespace robot::action {

class CheekyDriver final : public robot::action::ActuatorInterface {
 public:
  CheekyDriver(std::shared_ptr<robot::board::BoardChannel> channel,
               const robot::action::Actuator& action_config);
  ~CheekyDriver() override = default;

  absl::Status Init() override;
  std::string GetId() override;
  absl::Status SetAction(const robot::action::ActionPacket& action_packet) override;
  absl::Status Teardown() override;

  absl::Status SetSpeed(float value) override;
  absl::Status SetPosition(float angle) override;
  absl::Status SetTorque(float torque) override;

 private:
  std::shared_ptr<robot::board::BoardChannel> channel_;
  robot::action::Actuator action_config_;
  std::string id_;
  float deadband_ = 0.0f;
};

}  // namespace robot::action
