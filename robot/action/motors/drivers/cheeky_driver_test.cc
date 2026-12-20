#include "robot/action/motors/drivers/cheeky_driver.h"

#include <memory>
#include <string>

#include "absl/status/status.h"
#include "gtest/gtest.h"
#include "robot/action/proto/action_packet.pb.h"
#include "robot/board/interfaces/board_channel.h"

namespace robot::action {
namespace {

class RecordingChannel final : public robot::board::BoardChannel {
 public:
  absl::Status Enable() override {
    enable_calls_++;
    return absl::OkStatus();
  }
  absl::Status Disable() override {
    disable_calls_++;
    return disable_status_;
  }
  absl::Status SetTarget(robot::board::TargetMode mode, float value) override {
    last_mode_ = mode;
    last_value_ = value;
    set_target_calls_++;
    return absl::OkStatus();
  }
  absl::StatusOr<robot::board::ChannelFeedback> ReadFeedback() override {
    return absl::UnimplementedError("no feedback");
  }

  int enable_calls_ = 0;
  int disable_calls_ = 0;
  int set_target_calls_ = 0;
  robot::board::TargetMode last_mode_ = robot::board::TargetMode::kPosition;
  float last_value_ = 0.0f;
  absl::Status disable_status_ = absl::OkStatus();
};

Actuator MakeCheekyActuator(MotorType type, const std::string& name) {
  Actuator actuator;
  actuator.set_actuator_name(name);
  actuator.set_id(1);
  actuator.set_motor_type(type);
  actuator.set_board_name("cheeky");
  actuator.set_channel(0);
  return actuator;
}

TEST(CheekyDriverTest, ExplicitEnablePolicyPreventsInitSideEffects) {
  auto channel = std::make_shared<RecordingChannel>();
  auto config = MakeCheekyActuator(MOTOR_CHEEKY_AXIS, "pan");
  config.mutable_cheeky_config()->set_require_explicit_enable(true);
  CheekyDriver driver(channel, config);
  ASSERT_TRUE(driver.Init().ok());
  EXPECT_EQ(channel->enable_calls_, 0);
  ASSERT_TRUE(driver.SetTorque(1.0f).ok());
  EXPECT_EQ(channel->enable_calls_, 1);
}

TEST(CheekyDriverTest, AppliesDeadbandAndRejectsUnsupportedPayloads) {
  auto channel = std::make_shared<RecordingChannel>();
  auto config = MakeCheekyActuator(MOTOR_CHEEKY_AXIS, "pan");
  config.mutable_cheeky_config()->set_deadband(0.2f);
  CheekyDriver driver(channel, config);
  ASSERT_TRUE(driver.Init().ok());

  ActionPacket pkt;
  pkt.mutable_joint()->set_joint_name("pan");
  pkt.mutable_joint()->set_velocity(0.1);
  ASSERT_TRUE(driver.SetAction(pkt).ok());
  EXPECT_EQ(channel->last_mode_, robot::board::TargetMode::kVelocity);
  EXPECT_FLOAT_EQ(channel->last_value_, 0.0f);

  pkt.mutable_joint()->set_velocity(-0.5);
  ASSERT_TRUE(driver.SetAction(pkt).ok());
  EXPECT_FLOAT_EQ(channel->last_value_, -1.0f);

  pkt.mutable_joint()->set_position(10.0);
  EXPECT_EQ(driver.SetAction(pkt).code(), absl::StatusCode::kUnimplemented);
  EXPECT_EQ(channel->set_target_calls_, 2);
}

TEST(CheekyDriverTest, TriggerRejectsNegativeVelocityAndTeardownStopsAndDisables) {
  auto channel = std::make_shared<RecordingChannel>();
  auto config = MakeCheekyActuator(MOTOR_CHEEKY_TRIGGER, "fire");
  CheekyDriver driver(channel, config);
  ASSERT_TRUE(driver.Init().ok());

  EXPECT_EQ(driver.SetSpeed(-1.0f).code(), absl::StatusCode::kInvalidArgument);
  EXPECT_EQ(channel->set_target_calls_, 0);

  ASSERT_TRUE(driver.SetSpeed(1.0f).ok());
  EXPECT_FLOAT_EQ(channel->last_value_, 1.0f);

  ASSERT_TRUE(driver.Teardown().ok());
  EXPECT_FLOAT_EQ(channel->last_value_, 0.0f);
  EXPECT_EQ(channel->disable_calls_, 1);
}

}  // namespace
}  // namespace robot::action
