#include "robot/action/factory/action_factory.h"

#include "absl/status/status.h"
#include "config/proto/robot.pb.h"
#include "google/protobuf/repeated_ptr_field.h"
#include "gtest/gtest.h"

namespace robot::action {
namespace {

// Board-layer single action: MOTOR_STEPPER_NEMA17 bound to a MOCK board's
// STEP_DIR channel, so the resolution flow runs without hardware.
robot::action::SingleAction MakeBoardJointSingleAction() {
  robot::action::SingleAction single_action;
  single_action.set_action_type(robot::action::ActionType::ACTUATOR);

  auto* actuator = single_action.mutable_actuator();
  actuator->set_actuator_name("joint_1");
  actuator->set_id(1);
  actuator->set_motor_type(robot::action::MotorType::MOTOR_STEPPER_NEMA17);
  actuator->set_board_name("mock_board_1");
  actuator->set_channel(0);
  actuator->mutable_stepper_config()->set_steps_per_degree(1);
  actuator->mutable_stepper_config()->set_gear_ratio(1);
  actuator->set_operational_lower_limit(-90.0f);
  actuator->set_operational_upper_limit(90.0f);
  return single_action;
}

config::Robot MakeRobotWithMockBoard() {
  config::Robot robot_config;
  auto* board = robot_config.add_boards();
  board->set_name("mock_board_1");
  board->set_board_type(robot::board::BoardType::MOCK);
  auto* channel = board->add_channels();
  channel->set_index(0);
  channel->set_drive(robot::board::DriveInterface::STEP_DIR);
  return robot_config;
}

class ActionFactoryBoardPathTest : public ::testing::Test {
 protected:
  void TearDown() override {
    robot::board::BoardFactory::ResetForTesting();
  }
};

// Board-layer single action: MOTOR_STS3215 bound to a MOCK board's
// SERVO_BUS_UART channel, so the resolution flow runs without hardware
// (robot/board/AGENTS.md — MOTOR_STS3215 now resolves through
// BoardFactory like every other motor, no more transitional comm bridge).
robot::action::SingleAction MakeBoardServoSingleAction() {
  robot::action::SingleAction single_action;
  single_action.set_action_type(robot::action::ActionType::ACTUATOR);

  auto* actuator = single_action.mutable_actuator();
  actuator->set_actuator_name("servo_1");
  actuator->set_id(1);
  actuator->set_motor_type(robot::action::MotorType::MOTOR_STS3215);
  actuator->set_board_name("mock_bus_1");
  actuator->set_channel(0);
  actuator->set_operational_lower_limit(0.0f);
  actuator->set_operational_upper_limit(4095.0f);
  actuator->mutable_sts3215_config()->set_servo_id(1);
  return single_action;
}

config::Robot MakeRobotWithMockServoBoard() {
  config::Robot robot_config;
  auto* board = robot_config.add_boards();
  board->set_name("mock_bus_1");
  board->set_board_type(robot::board::BoardType::MOCK);
  auto* channel = board->add_channels();
  channel->set_index(0);
  channel->set_drive(robot::board::DriveInterface::SERVO_BUS_UART);
  return robot_config;
}

TEST_F(ActionFactoryBoardPathTest, CreatesSts3215DriverOverMockBoardChannel) {
  auto robot_config = MakeRobotWithMockServoBoard();

  auto action_or = robot::action::ActionFactory::CreateAction(MakeBoardServoSingleAction(),
                                                              robot_config.boards());

  ASSERT_TRUE(action_or.ok()) << action_or.status();
  EXPECT_EQ((*action_or)->GetId(), "sts3215_driver_servo_1");
}

// Board-layer single action: MOTOR_STEPPER_NEMA17 bound to a MOCK board's
// STEP_DIR channel, so the resolution flow runs without hardware
// (robot/board/AGENTS.md).
robot::action::SingleAction MakeBoardStepperSingleAction() {
  robot::action::SingleAction single_action;
  single_action.set_action_type(robot::action::ActionType::ACTUATOR);

  auto* actuator = single_action.mutable_actuator();
  actuator->set_actuator_name("stepper_1");
  actuator->set_id(1);
  actuator->set_motor_type(robot::action::MotorType::MOTOR_STEPPER_NEMA17);
  actuator->set_board_name("mock_stepper_1");
  actuator->set_channel(0);
  actuator->set_operational_lower_limit(-90.0f);
  actuator->set_operational_upper_limit(90.0f);
  actuator->mutable_stepper_config()->set_steps_per_degree(200.0f * 16.0f / 360.0f);
  actuator->mutable_stepper_config()->set_gear_ratio(1.0f);
  return single_action;
}

config::Robot MakeRobotWithMockStepperBoard() {
  config::Robot robot_config;
  auto* board = robot_config.add_boards();
  board->set_name("mock_stepper_1");
  board->set_board_type(robot::board::BoardType::MOCK);
  auto* channel = board->add_channels();
  channel->set_index(0);
  channel->set_drive(robot::board::DriveInterface::STEP_DIR);
  return robot_config;
}

TEST_F(ActionFactoryBoardPathTest, CreatesStepperDriverOverMockBoardChannel) {
  auto robot_config = MakeRobotWithMockStepperBoard();

  auto action_or = robot::action::ActionFactory::CreateAction(MakeBoardStepperSingleAction(),
                                                              robot_config.boards());

  ASSERT_TRUE(action_or.ok()) << action_or.status();
  EXPECT_EQ((*action_or)->GetId(), "stepper_driver_stepper_1");
}

TEST_F(ActionFactoryBoardPathTest, RejectsActuatorWithoutMotorType) {
  auto robot_config = MakeRobotWithMockBoard();
  auto single_action = MakeBoardJointSingleAction();
  single_action.mutable_actuator()->set_motor_type(robot::action::MotorType::MOTOR_INVALID);

  auto action_or = robot::action::ActionFactory::CreateAction(single_action, robot_config.boards());

  EXPECT_EQ(action_or.status().code(), absl::StatusCode::kInvalidArgument);
}

TEST_F(ActionFactoryBoardPathTest, ReportsUnknownBoardName) {
  auto robot_config = MakeRobotWithMockBoard();
  auto single_action = MakeBoardJointSingleAction();
  single_action.mutable_actuator()->set_board_name("no_such_board");

  auto action_or = robot::action::ActionFactory::CreateAction(single_action, robot_config.boards());

  EXPECT_EQ(action_or.status().code(), absl::StatusCode::kNotFound);
}

TEST_F(ActionFactoryBoardPathTest, ReportsUndeclaredChannel) {
  auto robot_config = MakeRobotWithMockBoard();
  auto single_action = MakeBoardJointSingleAction();
  single_action.mutable_actuator()->set_channel(5);

  auto action_or = robot::action::ActionFactory::CreateAction(single_action, robot_config.boards());

  EXPECT_EQ(action_or.status().code(), absl::StatusCode::kNotFound);
}

TEST_F(ActionFactoryBoardPathTest, RejectsMotorOnIncompatibleDrive) {
  auto robot_config = MakeRobotWithMockBoard();
  robot_config.mutable_boards(0)->mutable_channels(0)->set_drive(
      robot::board::DriveInterface::SERVO_BUS_UART);

  auto action_or = robot::action::ActionFactory::CreateAction(MakeBoardJointSingleAction(),
                                                              robot_config.boards());

  EXPECT_EQ(action_or.status().code(), absl::StatusCode::kInvalidArgument);
}

TEST(ActionFactoryTest, RetiredTiDemoIsRejectedBeforeBoardResolution) {
  auto action = MakeBoardJointSingleAction();
  action.mutable_actuator()->set_motor_type(MOTOR_TI_DEMO);
  auto result = ActionFactory::CreateAction(action, {});
  EXPECT_EQ(result.status().code(), absl::StatusCode::kInvalidArgument);
  EXPECT_NE(result.status().message().find("retired"), std::string::npos);
  action = MakeBoardJointSingleAction();
  action.mutable_actuator()->mutable_am243_ethercat_config();
  result = ActionFactory::CreateAction(action, {});
  EXPECT_EQ(result.status().code(), absl::StatusCode::kInvalidArgument);
  EXPECT_NE(result.status().message().find("retired"), std::string::npos);
}

TEST(ActionFactoryTest, RejectsDeprecatedActuatorType) {
  robot::action::SingleAction single_action;
  single_action.set_action_type(robot::action::ActionType::ACTUATOR);
  auto* actuator = single_action.mutable_actuator();
  actuator->set_actuator_name("legacy_joint_1");
  actuator->set_actuator_type(robot::action::ActuatorType::AM243_ETHERCAT_ACTUATOR);
  actuator->set_motor_type(robot::action::MotorType::MOTOR_TI_DEMO);
  actuator->set_board_name("am243_1");
  actuator->set_channel(0);

  auto action_or = robot::action::ActionFactory::CreateAction(
      single_action, google::protobuf::RepeatedPtrField<robot::board::Board>{});

  EXPECT_EQ(action_or.status().code(), absl::StatusCode::kInvalidArgument);
  EXPECT_NE(action_or.status().message().find("deprecated actuator_type"), std::string::npos);
}

TEST_F(ActionFactoryBoardPathTest, CreatesCheekyDriversOverMockBoardChannels) {
  config::Robot robot_config;
  auto* board = robot_config.add_boards();
  board->set_name("mock_cheeky");
  board->set_board_type(robot::board::BoardType::MOCK);
  auto* pan_ch = board->add_channels();
  pan_ch->set_index(0);
  pan_ch->set_drive(robot::board::DriveInterface::USB_HID_AXIS);
  auto* fire_ch = board->add_channels();
  fire_ch->set_index(1);
  fire_ch->set_drive(robot::board::DriveInterface::USB_HID_TRIGGER);

  SingleAction pan_action;
  pan_action.set_action_type(ActionType::ACTUATOR);
  pan_action.mutable_actuator()->set_actuator_name("cheeky_pan");
  pan_action.mutable_actuator()->set_id(1);
  pan_action.mutable_actuator()->set_motor_type(MotorType::MOTOR_CHEEKY_AXIS);
  pan_action.mutable_actuator()->set_board_name("mock_cheeky");
  pan_action.mutable_actuator()->set_channel(0);

  auto pan_or = ActionFactory::CreateAction(pan_action, robot_config.boards());
  ASSERT_TRUE(pan_or.ok()) << pan_or.status();
  EXPECT_EQ((*pan_or)->GetId(), "cheeky_driver_cheeky_pan");

  SingleAction fire_action;
  fire_action.set_action_type(ActionType::ACTUATOR);
  fire_action.mutable_actuator()->set_actuator_name("cheeky_fire");
  fire_action.mutable_actuator()->set_id(2);
  fire_action.mutable_actuator()->set_motor_type(MotorType::MOTOR_CHEEKY_TRIGGER);
  fire_action.mutable_actuator()->set_board_name("mock_cheeky");
  fire_action.mutable_actuator()->set_channel(1);

  auto fire_or = ActionFactory::CreateAction(fire_action, robot_config.boards());
  ASSERT_TRUE(fire_or.ok()) << fire_or.status();
  EXPECT_EQ((*fire_or)->GetId(), "cheeky_driver_cheeky_fire");

  fire_action.mutable_actuator()->set_channel(0);
  EXPECT_EQ(ActionFactory::CreateAction(fire_action, robot_config.boards()).status().code(),
            absl::StatusCode::kInvalidArgument);
}

}  // namespace
}  // namespace robot::action
