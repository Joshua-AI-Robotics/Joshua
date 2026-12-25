#include "config/validation.h"

#include <fcntl.h>
#include <unistd.h>

#include <cstdlib>
#include <filesystem>
#include <limits>
#include <string>

#include "google/protobuf/text_format.h"
#include "gtest/gtest.h"
#include "ros2/utils/packet_parser.h"

namespace config {
namespace {
config::Config MakeConfig() {
  config::Config config;
  auto& robot = *config.mutable_robot();
  EXPECT_TRUE(google::protobuf::TextFormat::ParseFromString(
      R"pb(
        boards {
          name: "bus"
          board_type: FEETECH_BUS
          comm {
            comm_type: SERIAL
            transport_type: MESSAGE
            serial_config { port: "/test/bus" baudrate: 1000000 message_adapter: CALLER_SIZED }
          }
          channels {
            index: 1
            drive: SERVO_BUS_UART
            servo_bus { servo_id: 1 }
          }
        }
        perceptions {
          single_perceptions {
            node { id: 1 node_type: POSITION_PUBLISHER }
            sensor_name: "joint"
            sensor_type: POSITION
            sts3215_encoder_config { board_name: "bus" channel: 1 }
          }
        }
      )pb",
      &robot));
  return config;
}

TEST(ValidationTest, DiscoveryModesAndDomainLimits) {
  Config config;
  auto& net = *config.mutable_general()->mutable_ros2_network();
  for (auto mode :
       {Ros2NetworkConfig::INHERIT, Ros2NetworkConfig::LOCALHOST, Ros2NetworkConfig::AUTOMATIC}) {
    net.set_discovery(mode);
    net.set_domain_id(101);
    EXPECT_TRUE(ValidateConfig(config).ok());
    net.set_domain_id(102);
    EXPECT_FALSE(ValidateConfig(config).ok());
    net.set_domain_id(0);
    net.set_participant_scan_count(1);
    EXPECT_FALSE(ValidateConfig(config).ok());
    net.clear_participant_scan_count();
    net.add_peers("192.0.2.2");
    EXPECT_FALSE(ValidateConfig(config).ok());
    net.clear_peers();
  }
  net.set_discovery(static_cast<Ros2NetworkConfig::Discovery>(999));
  EXPECT_FALSE(ValidateConfig(config).ok());
}

TEST(ValidationTest, StaticDiscoveryValidatesPeersAndPortRange) {
  Config config;
  auto& net = *config.mutable_general()->mutable_ros2_network();
  net.set_discovery(Ros2NetworkConfig::STATIC_PEERS);
  EXPECT_FALSE(ValidateConfig(config).ok());
  for (const auto* address : {"localhost", "::1", "0.0.0.0", "224.0.0.1", "255.255.255.255"}) {
    net.clear_peers();
    net.add_peers(address);
    EXPECT_FALSE(ValidateConfig(config).ok()) << address;
  }
  net.clear_peers();
  net.add_peers("192.0.2.2");
  EXPECT_TRUE(ValidateConfig(config).ok());
  EXPECT_EQ(ParticipantScanCount(net), 32u);
  for (auto count : {0, 1, 120, 121}) {
    net.set_participant_scan_count(count);
    EXPECT_EQ(ValidateConfig(config).ok(), count == 1 || count == 120);
  }
  net.set_domain_id(101);
  net.set_participant_scan_count(54);
  EXPECT_TRUE(ValidateConfig(config).ok());
  net.set_participant_scan_count(55);
  EXPECT_FALSE(ValidateConfig(config).ok());
}

TEST(ValidationTest, StsPositionHoldRequiresBoundedSpeedLimitsAndMatchingChannel) {
  auto config = MakeConfig();
  config.mutable_robot()->clear_perceptions();
  auto* action = config.mutable_robot()->mutable_actions()->add_single_actions();
  action->set_action_type(robot::action::ACTUATOR);
  action->mutable_node()->set_node_type(ros2::node::ACTUATOR_SUBSCRIBER);
  auto* actuator = action->mutable_actuator();
  actuator->set_motor_type(robot::action::MOTOR_STS3215);
  actuator->set_board_name("bus");
  actuator->set_channel(1);
  actuator->set_operational_upper_limit(4095);
  auto* sts = actuator->mutable_sts3215_config();
  sts->set_hold_position_on_enable(true);
  sts->set_move_speed(100);
  ASSERT_TRUE(ValidateConfig(config).ok()) << ValidateConfig(config);
  for (auto speed : {0, 32768}) {
    sts->set_move_speed(speed);
    EXPECT_FALSE(ValidateConfig(config).ok());
  }
  sts->set_move_speed(100);
  sts->set_servo_id(2);
  EXPECT_FALSE(ValidateConfig(config).ok());
  sts->set_servo_id(1);
  actuator->set_operational_upper_limit(4096);
  EXPECT_FALSE(ValidateConfig(config).ok());
  sts->set_hold_position_on_enable(false);
  EXPECT_TRUE(ValidateConfig(config).ok());
}

TEST(ValidationTest, FeetechServoIdsMustFitAnIndividualWireAddress) {
  auto config = MakeConfig();
  auto* servo = config.mutable_robot()->mutable_boards(0)->mutable_channels(0)->mutable_servo_bus();
  for (auto id : {1u, 253u}) {
    servo->set_servo_id(id);
    EXPECT_TRUE(ValidateConfig(config).ok()) << id;
  }
  for (auto id : {0u, 254u, 255u, 256u, 257u}) {
    servo->set_servo_id(id);
    EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument) << id;
  }
}

TEST(ValidationTest, ValidatesNamedReplayOnlyWhenConfigured) {
  Config config;
  auto* policy = config.mutable_ai()->mutable_action_policy();
  ASSERT_TRUE(ValidateConfig(config).ok());
  auto* named = policy->mutable_named();
  EXPECT_EQ(ValidateConfig(config).message(),
            "ai.action_policy.named.requirements.version must be 1");
  named->mutable_requirements()->set_version(1);
  EXPECT_EQ(ValidateConfig(config).message(),
            "ai.action_policy.named.questions must contain a question");
}

TEST(ValidationTest, ValidatesNamedActionPolicyBindingsAndLimits) {
  Config config;
  auto* policy = config.mutable_ai()->mutable_action_policy()->mutable_named();
  ASSERT_TRUE(google::protobuf::TextFormat::ParseFromString(
      R"pb(
        requirements {
          version: 1
          evidence { name: "instruction" kind: TEXT }
          joints { name: "wrist" mode: ABSOLUTE_POSITION unit: RADIANS minimum: 0 maximum: 1 }
        }
        questions {
          id: "pose"
          prompt: "Which pose?"
          inputs: "instruction"
          joint_name: "wrist"
          choices { label: "low" position: 0 }
          choices { label: "high" position: 1 }
          choices {
            label: "rest"
            no_command {}
          }
        }
      )pb",
      policy));
  ASSERT_TRUE(ValidateConfig(config).ok()) << ValidateConfig(config);
  using Policy = ai::inference::NamedActionPolicy;
  auto invalid = [&](const auto& change) {
    Config candidate = config;
    change(*candidate.mutable_ai()->mutable_action_policy()->mutable_named());
    EXPECT_EQ(ValidateConfig(candidate).code(), absl::StatusCode::kInvalidArgument);
  };
  invalid([](Policy& p) { p.mutable_requirements()->set_version(2); });
  invalid([](Policy& p) { p.clear_questions(); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_evidence(0)->clear_name(); });
  invalid(
      [](Policy& p) { *p.mutable_requirements()->add_evidence() = p.requirements().evidence(0); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_evidence(0)->clear_kind(); });
  invalid([](Policy& p) {
    p.mutable_requirements()->mutable_evidence(0)->set_kind(
        static_cast<Policy::Evidence::Kind>(99));
  });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_joints(0)->clear_name(); });
  invalid([](Policy& p) { *p.mutable_requirements()->add_joints() = p.requirements().joints(0); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_joints(0)->clear_mode(); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_joints(0)->clear_unit(); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_joints(0)->clear_minimum(); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_joints(0)->clear_maximum(); });
  invalid([](Policy& p) { p.mutable_requirements()->mutable_joints(0)->set_minimum(1); });
  invalid([](Policy& p) {
    p.mutable_requirements()->mutable_joints(0)->set_maximum(
        std::numeric_limits<double>::infinity());
  });
  invalid([](Policy& p) { p.mutable_questions(0)->clear_id(); });
  invalid([](Policy& p) { *p.add_questions() = p.questions(0); });
  invalid([](Policy& p) { p.mutable_questions(0)->clear_prompt(); });
  invalid([](Policy& p) { p.mutable_questions(0)->set_joint_name("missing"); });
  invalid([](Policy& p) { p.mutable_questions(0)->clear_inputs(); });
  invalid([](Policy& p) { p.mutable_questions(0)->add_inputs("missing"); });
  invalid([](Policy& p) { p.mutable_questions(0)->add_inputs("instruction"); });
  invalid([](Policy& p) { p.mutable_questions(0)->clear_choices(); });
  invalid([](Policy& p) { p.mutable_questions(0)->mutable_choices(0)->clear_label(); });
  invalid([](Policy& p) { p.mutable_questions(0)->mutable_choices(0)->set_label("rest"); });
  invalid([](Policy& p) { p.mutable_questions(0)->mutable_choices(0)->clear_position(); });
  invalid([](Policy& p) { p.mutable_questions(0)->mutable_choices(0)->set_position(-0.01); });
  invalid([](Policy& p) { p.mutable_questions(0)->mutable_choices(0)->set_position(1.01); });
  invalid([](Policy& p) {
    p.mutable_questions(0)->mutable_choices(0)->set_position_delta(
        std::numeric_limits<double>::quiet_NaN());
  });
}

TEST(ValidationTest, ValidatesOperatorGoalActions) {
  Config config;
  auto* policy = config.mutable_ai()->mutable_action_policy()->mutable_named();
  ASSERT_TRUE(google::protobuf::TextFormat::ParseFromString(
      R"pb(
        requirements {
          version: 1
          evidence { name: "goal" kind: JSON }
          evidence { name: "frame" kind: RGB8 }
          joints { name: "pan" mode: ABSOLUTE_POSITION unit: RADIANS minimum: -1 maximum: 1 }
        }
        questions {
          id: "locate"
          operator_goal {}
          tracking { max_sample_skew_ms: 20 max_displacement_rad: 0.1 }
          inputs: "goal"
          inputs: "frame"
          joint_name: "pan"
          choices { label: "pan_left" position_delta: -0.1 }
          choices { label: "pan_right" position_delta: 0.1 }
          choices {
            label: "hold"
            no_command {}
          }
          choices {
            label: "finished"
            no_command {}
          }
          choices {
            label: "ask_operator"
            no_command {}
          }
        }
      )pb",
      policy));
  ASSERT_TRUE(ValidateConfig(config).ok());
  Config test_config;
  test_config.mutable_general()->set_operation_mode(General::MODE_TEST);
  test_config.mutable_robot();
  auto* model = test_config.mutable_ai()->mutable_models()->add_single_models();
  model->set_model_type(ai::models::OPENAI_DECISIONS);
  auto* settings = model->mutable_openai_decisions_config();
  settings->set_model("gpt-6-luna");
  settings->set_min_confidence(0.5);
  settings->set_deadline_ms(100);
  settings->set_max_receipt_age_ms(100);
  settings->set_max_attempts(1);
  *settings->mutable_policy() = *policy;
  EXPECT_TRUE(ValidateConfig(test_config).ok());
  auto* calibration =
      settings->mutable_policy()->mutable_questions(0)->mutable_tracking()->mutable_calibration();
  calibration->set_zero(0);
  calibration->set_radians_per_unit(0.01);
  calibration->set_native_unit("sts3215_tick");
  EXPECT_FALSE(ValidateConfig(test_config).ok());

  auto invalid = [&](auto change) {
    Config candidate = config;
    change(*candidate.mutable_ai()->mutable_action_policy()->mutable_named());
    EXPECT_FALSE(ValidateConfig(candidate).ok());
  };
  invalid([](auto& p) { p.mutable_questions(0)->clear_tracking(); });
  invalid([](auto& p) { p.mutable_questions(0)->mutable_inputs()->RemoveLast(); });
  invalid([](auto& p) {
    p.mutable_requirements()->mutable_evidence(0)->set_kind(
        ai::inference::NamedActionPolicy::Evidence::TEXT);
  });
  invalid([](auto& p) { p.mutable_questions(0)->mutable_choices(0)->set_position(0); });
  invalid([](auto& p) { p.mutable_questions(0)->mutable_choices(0)->set_position_delta(0); });
  auto* question = policy->mutable_questions(0);
  question->mutable_operator_goal()->set_directional_tracking(true);
  EXPECT_FALSE(ValidateConfig(config).ok());
  question->mutable_tracking()->set_horizontal_focal_length_widths(1.08);
  ASSERT_TRUE(ValidateConfig(config).ok());
  invalid([](auto& p) {
    p.mutable_questions(0)->mutable_operator_goal()->set_allow_measured_targets(true);
  });
  invalid([](auto& p) { p.mutable_questions(0)->mutable_choices(0)->set_position_delta(0.1); });
  invalid([](auto& p) {
    auto* question = p.mutable_questions(0);
    question->clear_choices();
    auto* step = question->add_choices();
    step->set_label("step");
    step->set_position_delta(0.1);
  });
}

TEST(ValidationTest, ReportsTheFailingOpenAIDecisionsPolicyPath) {
  Config config;
  auto* models = config.mutable_ai()->mutable_models();
  models->add_single_models()->set_model_type(ai::models::RANDOM_NOISE);
  auto* model = models->add_single_models();
  model->set_model_type(ai::models::OPENAI_DECISIONS);
  auto* settings = model->mutable_openai_decisions_config();
  settings->set_model("gpt-6-luna");
  settings->set_min_confidence(0);
  settings->set_deadline_ms(1);
  settings->set_max_receipt_age_ms(1);
  settings->set_max_attempts(1);
  EXPECT_EQ(
      ValidateConfig(config).message(),
      "ai.models.single_models[1].openai_decisions_config.policy.requirements.version must be 1");
  settings->mutable_policy()->mutable_requirements()->set_version(1);
  EXPECT_EQ(ValidateConfig(config).message(),
            "ai.models.single_models[1].openai_decisions_config.policy.questions must contain a "
            "question");
}

TEST(ValidationTest, ValidatesOpenAIDecisionsProviderAndBudgets) {
  Config config;
  auto* model = config.mutable_ai()->mutable_models()->add_single_models();
  model->set_model_type(ai::models::OPENAI_DECISIONS);
  EXPECT_FALSE(ValidateConfig(config).ok());
  auto* settings = model->mutable_openai_decisions_config();
  ASSERT_TRUE(google::protobuf::TextFormat::ParseFromString(
      R"pb(
        model: "gpt-6-luna"
        min_confidence: 0
        deadline_ms: 1
        max_receipt_age_ms: 1
        max_attempts: 1
        policy {
          requirements {
            version: 1
            evidence { name: "part" kind: TEXT }
            joints { name: "hinge" mode: ABSOLUTE_POSITION unit: RADIANS minimum: 0 maximum: 1 }
          }
          questions {
            id: "pose"
            prompt: "Move?"
            inputs: "part"
            joint_name: "hinge"
            choices {
              label: "hold"
              no_command {}
            }
            choices { label: "move" position: 1 }
          }
        }
      )pb",
      settings));
  ASSERT_TRUE(ValidateConfig(config).ok());
  auto* limits = settings->mutable_policy()->mutable_questions(0)->mutable_tracking();
  EXPECT_FALSE(ValidateConfig(config).ok());
  limits->set_max_sample_skew_ms(10);
  EXPECT_FALSE(ValidateConfig(config).ok());
  config.mutable_general()->set_operation_mode(General::MODE_SIMULATION);
  EXPECT_TRUE(ValidateConfig(config).ok());
  config.mutable_robot();
  EXPECT_FALSE(ValidateConfig(config).ok());
  config.clear_robot();
  limits->set_max_displacement_rad(std::numeric_limits<double>::infinity());
  EXPECT_FALSE(ValidateConfig(config).ok());
  limits->set_max_displacement_rad(-0.1);
  EXPECT_FALSE(ValidateConfig(config).ok());
  config.mutable_general()->set_operation_mode(General::MODE_INFERENCE);
  limits->set_max_displacement_rad(0);
  EXPECT_TRUE(ValidateConfig(config).ok());
  for (double invalid_focal_length : {0.,
                                      -1.,
                                      std::numeric_limits<double>::infinity(),
                                      std::numeric_limits<double>::quiet_NaN()}) {
    limits->set_horizontal_focal_length_widths(invalid_focal_length);
    EXPECT_FALSE(ValidateConfig(config).ok());
  }
  limits->set_horizontal_focal_length_widths(1.08);
  EXPECT_TRUE(ValidateConfig(config).ok());
  auto* calibration = limits->mutable_calibration();
  EXPECT_FALSE(ValidateConfig(config).ok());
  calibration->set_native_unit("ticks");
  calibration->set_zero(2048);
  EXPECT_FALSE(ValidateConfig(config).ok());
  calibration->set_radians_per_unit(-0.001);
  settings->set_min_route_confidence(0);
  EXPECT_TRUE(ValidateConfig(config).ok());
  settings->set_min_route_confidence(1);
  settings->set_min_confidence(1);
  settings->set_max_attempts(3);
  EXPECT_TRUE(ValidateConfig(config).ok());
  auto invalid = [&](auto change) {
    Config candidate = config;
    change(*candidate.mutable_ai()
                ->mutable_models()
                ->mutable_single_models(0)
                ->mutable_openai_decisions_config());
    EXPECT_FALSE(ValidateConfig(candidate).ok());
  };
  invalid([](auto& s) { s.set_jpeg_quality(0); });
  invalid([](auto& s) { s.set_jpeg_quality(101); });
  for (unsigned quality : {1u, 100u}) {
    settings->set_jpeg_quality(quality);
    EXPECT_TRUE(ValidateConfig(config).ok());
  }
  invalid([](auto& s) { s.set_min_route_confidence(-0.1); });
  invalid([](auto& s) { s.set_min_route_confidence(1.1); });
  invalid([](auto& s) { s.set_min_route_confidence(std::numeric_limits<double>::quiet_NaN()); });
  invalid([](auto& s) { s.clear_min_confidence(); });
  invalid([](auto& s) { s.set_min_confidence(-0.1); });
  invalid([](auto& s) { s.set_min_confidence(1.1); });
  invalid([](auto& s) { s.set_min_confidence(std::numeric_limits<double>::quiet_NaN()); });
  invalid([](auto& s) { s.clear_model(); });
  invalid([](auto& s) { s.clear_deadline_ms(); });
  invalid([](auto& s) { s.clear_max_receipt_age_ms(); });
  invalid([](auto& s) { s.clear_max_attempts(); });
  invalid([](auto& s) { s.set_max_attempts(4); });
  invalid([](auto& s) { s.clear_policy(); });
  invalid(
      [](auto& s) { s.mutable_policy()->mutable_questions(0)->mutable_choices()->RemoveLast(); });
  for (const std::string blank : {" \t", "\u00a0\u3000"}) {
    invalid([&](auto& s) {
      s.mutable_policy()->mutable_questions(0)->mutable_choices(0)->set_label(blank);
    });
  }
  auto* question = settings->mutable_policy()->mutable_questions(0);
  question->mutable_choices(0)->set_label("\u3000\u5de6");
  for (int i = question->choices_size(); i < 255; ++i) {
    auto* choice = question->add_choices();
    choice->set_label(std::to_string(i));
    choice->mutable_no_command();
  }
  EXPECT_TRUE(ValidateConfig(config).ok());
  invalid([](auto& s) {
    auto* extra = s.mutable_policy()->mutable_questions(0)->add_choices();
    extra->set_label("extra");
    extra->mutable_no_command();
  });
  model->set_model_type(ai::models::RANDOM_NOISE);
  EXPECT_FALSE(ValidateConfig(config).ok());
}

TEST(ValidationTest, ResolvesBoardWithoutOpeningHardware) {
  EXPECT_TRUE(ValidateConfig(MakeConfig()).ok());
}

TEST(ValidationTest, MixedScalarAndActuatorMustShareOneBusProcess) {
  auto c = MakeConfig();
  auto* b = c.mutable_robot()->mutable_boards(0);
  b->set_board_type(robot::board::TEENSY41);
  b->mutable_comm()->set_transport_type(robot::comm::FRAME_STREAM);
  b->mutable_comm()->mutable_serial_config()->set_message_adapter(robot::comm::JOSHUA_WIRE);
  b->mutable_firmware()->set_communication_watchdog_us(1000000);
  b->mutable_firmware()->set_target_watchdog_us(500000);
  b->mutable_joshua_wire_host_policy()->set_heartbeat_period_ms(100);
  b->mutable_joshua_wire_host_policy()->set_telemetry_bytes_per_second(10000);
  auto* s = c.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
  s->set_sensor_type(robot::perception::SCALAR);
  s->mutable_node()->set_node_type(ros2::node::BOARD_PUBSUB);
  auto* scalar = s->mutable_joshua_wire_scalar_config();
  scalar->set_board_name("bus");
  scalar->set_function_id(128);
  scalar->set_period_us(10000);
  auto* p = s->mutable_node()->add_publishers();
  p->set_topic("/scalar");
  p->set_ros2_data_type(ros2::data_type::UINT8_MULTI_ARRAY);
  p->set_publish_rate_hz(50);
  auto* a = c.mutable_robot()->mutable_actions()->add_single_actions();
  a->mutable_node()->set_id(1);
  a->mutable_node()->set_node_type(ros2::node::BOARD_PUBSUB);
  a->set_action_type(robot::action::ACTUATOR);
  a->mutable_actuator()->set_board_name("bus");
  a->mutable_actuator()->set_channel(1);
  a->mutable_actuator()->set_motor_type(robot::action::MOTOR_STEPPER_NEMA17);
  a->mutable_actuator()->mutable_stepper_config()->set_require_explicit_enable(true);
  ASSERT_TRUE(ValidateConfig(c).ok()) << ValidateConfig(c);
  a->mutable_node()->set_id(2);
  EXPECT_FALSE(ValidateConfig(c).ok());
  a->mutable_node()->set_id(1);
  b->mutable_firmware()->set_communication_watchdog_us(341000);
  EXPECT_FALSE(ValidateConfig(c).ok());
  b->mutable_firmware()->set_communication_watchdog_us(1000000);
  a->mutable_actuator()->mutable_stepper_config()->set_require_explicit_enable(false);
  EXPECT_FALSE(ValidateConfig(c).ok());
}

TEST(ValidationTest, BoardPubSubUsesNineAndRejectsRemovedBusNames) {
  for (const auto* name : {"MCU_BUS", "DEVICE_BUS", "BOARD_NODE"}) {
    ros2::node::NodeType type;
    EXPECT_FALSE(ros2::node::NodeType_Parse(name, &type)) << name;
  }
  auto board_config = MakeConfig();
  auto* node = board_config.mutable_robot()
                   ->mutable_perceptions()
                   ->mutable_single_perceptions(0)
                   ->mutable_node();
  ASSERT_TRUE(google::protobuf::TextFormat::ParseFromString("id: 1 node_type: 9", node));
  EXPECT_EQ(node->node_type(), ros2::node::BOARD_PUBSUB);
  EXPECT_TRUE(ValidateConfig(board_config).ok());
  for (const auto value : {10, 11}) {
    auto config = MakeConfig();
    config.mutable_robot()
        ->mutable_perceptions()
        ->mutable_single_perceptions(0)
        ->mutable_node()
        ->set_node_type(static_cast<ros2::node::NodeType>(value));
    EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument) << value;
  }
}

TEST(ValidationTest, ValidatesRobotClockWithoutOpeningDevice) {
  auto config = MakeConfig();
  auto* clock = config.mutable_general()->mutable_robot_clock();
  clock->set_require_ptp(true);
  EXPECT_TRUE(ValidateConfig(config).ok());
  clock->set_ptp_device("/nonexistent-joshua-test/ptp");
  EXPECT_TRUE(ValidateConfig(config).ok());
  clock->set_source(config::RobotClockConfig::UTC);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, SerialMessagesRequireAnExplicitAdapter) {
  auto config = MakeConfig();
  auto* serial = config.mutable_robot()->mutable_boards(0)->mutable_comm()->mutable_serial_config();
  serial->clear_message_adapter();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  serial->set_message_adapter(static_cast<robot::comm::SerialMessageAdapter>(999));
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  serial->set_message_adapter(robot::comm::JOSHUA_WIRE);
  EXPECT_TRUE(ValidateConfig(config).ok());
  serial->set_exchange_timeout_ms(0);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, RejectsMissingBoardAndChannel) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  robot.mutable_boards(0)->set_name("other");
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kNotFound);
  robot.mutable_boards(0)->set_name("bus");
  robot.mutable_boards(0)->clear_channels();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kNotFound);
}
TEST(ValidationTest, BoardSensorsSharePortOnlyWithinOneNode) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  auto sensor = robot.perceptions().single_perceptions(0);
  *robot.mutable_perceptions()->add_single_perceptions() = sensor;
  EXPECT_TRUE(ValidateConfig(config).ok());
  robot.mutable_perceptions()->mutable_single_perceptions(1)->mutable_node()->set_id(2);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, SerialAliasesShareOwnershipAndTimingPolicy) {
  const int master = posix_openpt(O_RDWR | O_NOCTTY);
  ASSERT_GE(master, 0);
  struct Cleanup {
    int master;
    std::filesystem::path directory;
    ~Cleanup() {
      close(master);
      if (!directory.empty()) std::filesystem::remove_all(directory);
    }
  } cleanup{master, {}};
  ASSERT_EQ(grantpt(master), 0);
  ASSERT_EQ(unlockpt(master), 0);
  char directory[] = "/tmp/joshua-config-alias-XXXXXX";
  ASSERT_NE(mkdtemp(directory), nullptr);
  cleanup.directory = directory;
  const auto alias = cleanup.directory / "serial";
  const std::string port = ptsname(master);
  std::filesystem::create_symlink(port, alias);

  auto config = MakeConfig();
  auto* robot = config.mutable_robot();
  robot->mutable_boards(0)->mutable_comm()->mutable_serial_config()->set_port(port);
  auto* second_board = robot->add_boards();
  *second_board = robot->boards(0);
  second_board->set_name("aliased_bus");
  second_board->mutable_comm()->mutable_serial_config()->set_port(alias.string());
  auto* second_sensor = robot->mutable_perceptions()->add_single_perceptions();
  *second_sensor = robot->perceptions().single_perceptions(0);
  second_sensor->set_sensor_name("second_joint");
  second_sensor->mutable_sts3215_encoder_config()->set_board_name("aliased_bus");
  second_sensor->mutable_node()->set_id(2);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  second_sensor->mutable_node()->set_id(1);
  EXPECT_TRUE(ValidateConfig(config).ok());
  second_board->mutable_comm()->mutable_serial_config()->set_baudrate(9600);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  second_board->mutable_comm()->mutable_serial_config()->set_baudrate(1000000);
  second_board->mutable_comm()->mutable_serial_config()->set_post_open_settle_ms(1);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  second_board->mutable_comm()->mutable_serial_config()->set_post_open_settle_ms(0);
  for (auto& board : *robot->mutable_boards()) {
    board.mutable_comm()->mutable_serial_config()->set_message_adapter(robot::comm::JOSHUA_WIRE);
  }
  EXPECT_TRUE(ValidateConfig(config).ok());
  second_board->mutable_comm()->mutable_serial_config()->set_exchange_timeout_ms(101);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, DirectAndBoardSensorsCannotOpenSamePortInDifferentNodes) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  auto* sensor = robot.mutable_perceptions()->add_single_perceptions();
  sensor->set_sensor_name("lidar");
  sensor->set_sensor_type(robot::perception::RANGE_SCAN);
  sensor->mutable_node()->set_id(2);
  sensor->mutable_node()->set_node_type(ros2::node::LIDAR_PUBLISHER);
  auto* comm = sensor->mutable_lds01_config()->mutable_comm();
  *comm = robot.boards(0).comm();
  comm->set_transport_type(robot::comm::BYTE_STREAM);
  comm->mutable_serial_config()->clear_message_adapter();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, ActuatorAndFeedbackMustShareOneProcess) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  auto* action = robot.mutable_actions()->add_single_actions();
  action->mutable_node()->set_id(2);
  action->mutable_node()->set_node_type(ros2::node::ACTUATOR_SUBSCRIBER);
  action->mutable_actuator()->set_board_name("bus");
  action->mutable_actuator()->set_channel(1);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  auto* node = robot.mutable_perceptions()->mutable_single_perceptions(0)->mutable_node();
  node->set_id(2);
  node->set_node_type(ros2::node::ACTUATOR_SUBSCRIBER);
  EXPECT_TRUE(ValidateConfig(config).ok());
}
TEST(ValidationTest, ResourceOnlySensorWithoutOutputsDoesNotRequirePublisherCapability) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  robot.mutable_perceptions()->mutable_single_perceptions(0)->mutable_node()->set_node_type(
      ros2::node::CAMERA_PUBLISHER);
  // No outputs are requested; retain resource-only validation for this entry.
  EXPECT_TRUE(ValidateConfig(config).ok());
}

TEST(ValidationTest, RejectsOutputsThatTheSelectedComponentNodeCannotPublish) {
  auto config = MakeConfig();
  auto* sensor = config.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
  auto* output = sensor->mutable_node()->add_publishers();
  output->set_topic("joint/position");
  output->set_ros2_data_type(ros2::data_type::FLOAT32);
  output->set_publish_rate_hz(30);
  EXPECT_TRUE(ValidateConfig(config).ok());
  sensor->mutable_node()->set_node_type(ros2::node::BOARD_PUBSUB);
  EXPECT_TRUE(ValidateConfig(config).ok());
  for (const auto type : {ros2::node::CAMERA_PUBLISHER,
                          ros2::node::LIDAR_PUBLISHER,
                          ros2::node::ACTUATOR_SUBSCRIBER}) {
    sensor->mutable_node()->set_node_type(type);
    auto status = ValidateConfig(config);
    EXPECT_EQ(status.code(), absl::StatusCode::kInvalidArgument);
    EXPECT_NE(status.message().find("Sensor 'joint'"), absl::string_view::npos);
    EXPECT_NE(status.message().find("node.node_type"), absl::string_view::npos);
  }
}
TEST(ValidationTest, RejectsUnspecifiedNodeType) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  robot.mutable_perceptions()->mutable_single_perceptions(0)->mutable_node()->clear_node_type();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, RejectsConflictingNodeTypesForOneProcess) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  auto sensor = robot.perceptions().single_perceptions(0);
  sensor.mutable_node()->set_node_type(ros2::node::ACTUATOR_SUBSCRIBER);
  *robot.mutable_perceptions()->add_single_perceptions() = sensor;
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, ValidatesControlPolicyAndCommandSourceIdentity) {
  auto config = MakeConfig();
  config.mutable_robot()->clear_perceptions();
  auto* a = config.mutable_robot()->mutable_actions()->add_single_actions();
  a->set_action_type(robot::action::ACTUATOR);
  a->mutable_actuator()->set_board_name("bus");
  a->mutable_actuator()->set_channel(1);
  a->mutable_actuator()->set_actuator_name("joint");
  a->mutable_actuator()->set_motor_type(robot::action::MOTOR_STS3215);
  a->mutable_node()->set_node_type(ros2::node::ACTUATOR_SUBSCRIBER);
  auto* sub = a->mutable_node()->add_subscriptions();
  sub->set_topic("/joint/position");
  sub->set_ros2_data_type(ros2::data_type::FLOAT32);
  auto* policy = a->mutable_actuator()->mutable_control_policy();
  ASSERT_TRUE(ValidateConfig(config).ok());
  policy->set_command_timeout_ms(0);
  EXPECT_FALSE(ValidateConfig(config).ok());
  policy->set_command_timeout_ms(100);
  policy->set_max_input_age_ms(10);
  EXPECT_FALSE(ValidateConfig(config).ok());  // Numeric input has no acquisition stamp.
  sub->set_ros2_data_type(ros2::data_type::JOINT_STATE);
  ASSERT_TRUE(ValidateConfig(config).ok()) << ValidateConfig(config);
  sub->set_source_id("policy");
  EXPECT_FALSE(ValidateConfig(config).ok());  // Default owner no longer exists.
  policy->set_initial_source("policy");
  ASSERT_TRUE(ValidateConfig(config).ok());
  sub->set_source_id("../invalid");
  EXPECT_FALSE(ValidateConfig(config).ok());
}

TEST(ValidationTest, ObservationPacketModeIsExplicitAndUnitsMatchTheChannel) {
  auto config = MakeConfig();
  auto* sensor = config.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
  auto* p = sensor->mutable_node()->add_publishers();
  p->set_topic("/raw");
  p->set_publish_rate_hz(20);
  p->set_observation_packet(true);
  p->set_ros2_data_type(ros2::data_type::JOINT_STATE);
  EXPECT_FALSE(ValidateConfig(config).ok());
  p->set_ros2_data_type(ros2::data_type::UINT8_MULTI_ARRAY);
  ASSERT_TRUE(ValidateConfig(config).ok());
  sensor->mutable_observation_policy()->set_stale_after_ms(0);
  EXPECT_FALSE(ValidateConfig(config).ok());
  sensor->mutable_observation_policy()->set_stale_after_ms(100);
  config.mutable_robot()->mutable_boards(0)->mutable_channels(0)->set_drive(robot::board::STEP_DIR);
  EXPECT_FALSE(ValidateConfig(config).ok());
}

TEST(ValidationTest, DirectSensorsDoNotRequireBoards) {
  config::Config config;
  auto& robot = *config.mutable_robot();
  auto* sensor = robot.mutable_perceptions()->add_single_perceptions();
  sensor->set_sensor_name("scan");
  sensor->set_sensor_type(robot::perception::RANGE_SCAN);
  sensor->mutable_node()->set_node_type(ros2::node::LIDAR_PUBLISHER);
  auto* comm = sensor->mutable_lds01_config()->mutable_comm();
  comm->set_comm_type(robot::comm::SERIAL);
  comm->set_transport_type(robot::comm::BYTE_STREAM);
  comm->mutable_serial_config()->set_port("/test/scan");
  comm->mutable_serial_config()->set_baudrate(230400);
  EXPECT_TRUE(ValidateConfig(config).ok());
  comm->mutable_serial_config()->clear_baudrate();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, SensorsWithoutCommDoNotRequireSerialSettings) {
  config::Config config;
  auto& robot = *config.mutable_robot();
  auto* sensor = robot.mutable_perceptions()->add_single_perceptions();
  sensor->set_sensor_name("camera");
  sensor->set_sensor_type(robot::perception::IMAGE);
  sensor->mutable_node()->set_node_type(ros2::node::CAMERA_PUBLISHER);
  sensor->mutable_opencv_config()->set_id(0);
  sensor->mutable_opencv_config()->set_fourcc("MJPG");
  EXPECT_TRUE(ValidateConfig(config).ok());
}
TEST(ValidationTest, RejectsInvalidCameraPixelFormatBeforeOpeningHardware) {
  config::Config config;
  auto* sensor = config.mutable_robot()->mutable_perceptions()->add_single_perceptions();
  sensor->set_sensor_name("camera");
  sensor->set_sensor_type(robot::perception::IMAGE);
  sensor->mutable_node()->set_node_type(ros2::node::CAMERA_PUBLISHER);
  auto* camera = sensor->mutable_opencv_config();
  // An omitted field must fail the same preflight check as an explicit empty value.
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  for (const auto* format : {"", "M", "MJ", "MJP", "MJPG-extra"}) {
    SCOPED_TRACE(format);
    camera->set_fourcc(format);
    const auto status = ValidateConfig(config);
    EXPECT_EQ(status.code(), absl::StatusCode::kInvalidArgument);
    EXPECT_NE(status.message().find("opencv_config.fourcc"), std::string::npos);
  }
  // Validation checks format syntax, not which formats a connected camera supports.
  for (const auto* format : {"MJPG", "YUYV", "ABCD"}) {
    SCOPED_TRACE(format);
    camera->set_fourcc(format);
    EXPECT_TRUE(ValidateConfig(config).ok());
  }
}
TEST(ValidationTest, ValidatesLibcameraConfigRangesAndOutputType) {
  config::Config config;
  auto* sensor = config.mutable_robot()->mutable_perceptions()->add_single_perceptions();
  sensor->set_sensor_name("pi_cam");
  sensor->set_sensor_type(robot::perception::IMAGE);
  auto* node = sensor->mutable_node();
  node->set_id(1);
  node->set_node_type(ros2::node::CAMERA_PUBLISHER);
  auto* pub = node->add_publishers();
  pub->set_topic("rpi_camera/image_raw");
  pub->set_ros2_data_type(ros2::data_type::IMAGE);
  pub->set_publish_rate_hz(30);
  auto* camera = sensor->mutable_libcamera_config();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  camera->set_width(640);
  camera->set_height(480);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  camera->set_fps(1001);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  camera->set_fps(30);
  EXPECT_TRUE(ValidateConfig(config).ok());
  camera->set_buffer_count(1);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  camera->set_buffer_count(17);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  camera->set_buffer_count(2);
  EXPECT_TRUE(ValidateConfig(config).ok());
  camera->set_buffer_count(16);
  EXPECT_TRUE(ValidateConfig(config).ok());
  pub->set_ros2_data_type(ros2::data_type::FLOAT32);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  pub->set_ros2_data_type(ros2::data_type::IMAGE);
  sensor->set_sensor_type(robot::perception::POSITION);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, ValidatesSerialSettingsOnResolvedBoards) {
  auto config = MakeConfig();
  auto& robot = *config.mutable_robot();
  robot.mutable_boards(0)->mutable_comm()->mutable_serial_config()->clear_port();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  robot.mutable_boards(0)->mutable_comm()->mutable_serial_config()->set_port("/test/bus");
  robot.mutable_boards(0)->mutable_comm()->mutable_serial_config()->clear_baudrate();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, RejectsIncompleteSensorDefinitions) {
  auto config = MakeConfig();
  auto* sensor = config.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
  sensor->clear_sensor_name();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  sensor->set_sensor_name("joint");
  sensor->clear_sensor_type();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  sensor->set_sensor_type(robot::perception::POSITION);
  sensor->clear_sts3215_encoder_config();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, RejectsInvalidSerialTimingWithoutHardware) {
  auto config = MakeConfig();
  config.mutable_robot()
      ->mutable_boards(0)
      ->mutable_comm()
      ->mutable_serial_config()
      ->set_message_adapter(robot::comm::JOSHUA_WIRE);
  auto* serial = config.mutable_robot()->mutable_boards(0)->mutable_comm()->mutable_serial_config();
  serial->set_exchange_timeout_ms(0);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  serial->set_exchange_timeout_ms(250);
  serial->set_post_open_settle_ms(2000);
  EXPECT_TRUE(ValidateConfig(config).ok());
}

TEST(ValidationTest, HostCoordinatorPolicyCannotBeIgnoredOnOtherTransports) {
  auto config = MakeConfig();
  auto* board = config.mutable_robot()->mutable_boards(0);
  board->mutable_joshua_wire_host_policy()->set_operation_timeout_ms(200);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, SerialIoPolicyIsValidatedBeforeHardwareAccess) {
  auto config = MakeConfig();
  auto* policy = config.mutable_robot()
                     ->mutable_boards(0)
                     ->mutable_comm()
                     ->mutable_serial_config()
                     ->mutable_io_policy();
  policy->set_write_timeout_ms(0);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  policy->set_write_timeout_ms(100);
  EXPECT_TRUE(ValidateConfig(config).ok());
  policy->set_max_pending_operations(0);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, SharedSerialPortRequiresSameTimingPolicy) {
  auto config = MakeConfig();
  config.mutable_robot()
      ->mutable_boards(0)
      ->mutable_comm()
      ->mutable_serial_config()
      ->set_message_adapter(robot::comm::JOSHUA_WIRE);
  auto* robot = config.mutable_robot();
  auto second_board = robot->boards(0);
  second_board.set_name("second");
  second_board.mutable_comm()->mutable_serial_config()->set_exchange_timeout_ms(100);
  *robot->add_boards() = second_board;
  auto sensor = robot->perceptions().single_perceptions(0);
  sensor.set_sensor_name("second_joint");
  sensor.mutable_sts3215_encoder_config()->set_board_name("second");
  *robot->mutable_perceptions()->add_single_perceptions() = sensor;
  EXPECT_TRUE(ValidateConfig(config).ok());  // Explicit 100 equals the JoshuaWire default.
  auto* policy =
      robot->mutable_boards(1)->mutable_comm()->mutable_serial_config()->mutable_io_policy();
  policy->set_read_timeout_ms(500);
  EXPECT_TRUE(ValidateConfig(config).ok());
  policy->set_read_timeout_ms(501);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  policy->clear_read_timeout_ms();
  robot->mutable_boards(1)->mutable_comm()->mutable_serial_config()->set_post_open_settle_ms(2000);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

config::Config MakeMixedSerialConfig() {
  auto config = MakeConfig();
  auto* robot = config.mutable_robot();
  robot->clear_perceptions();
  robot->mutable_boards(0)->mutable_comm()->mutable_serial_config()->set_baudrate(115200);
  auto jw_board = robot->boards(0);
  jw_board.set_name("jw");
  jw_board.set_board_type(robot::board::ESP32);
  jw_board.set_protocol(robot::board::JOSHUA_WIRE);
  auto* serial = jw_board.mutable_comm()->mutable_serial_config();
  serial->set_message_adapter(robot::comm::JOSHUA_WIRE);
  serial->set_exchange_timeout_ms(500);
  jw_board.clear_channels();
  auto* channel = jw_board.add_channels();
  channel->set_index(0);
  channel->set_drive(robot::board::STEP_DIR);
  auto* step = channel->mutable_step_dir();
  step->set_max_pulse_rate_hz(1000);
  step->set_step_pin(2);
  step->set_dir_pin(3);
  step->set_enable_pin(4);
  *robot->add_boards() = jw_board;
  for (const auto& board : robot->boards()) {
    auto* action = robot->mutable_actions()->add_single_actions();
    action->mutable_node()->set_id(1);
    action->mutable_node()->set_node_type(ros2::node::ACTUATOR_SUBSCRIBER);
    action->mutable_actuator()->set_actuator_name(board.name());
    action->mutable_actuator()->set_board_name(board.name());
    action->mutable_actuator()->set_channel(board.channels(0).index());
    action->mutable_actuator()->set_motor_type(board.board_type() == robot::board::ESP32
                                                   ? robot::action::MOTOR_STEPPER_NEMA17
                                                   : robot::action::MOTOR_STS3215);
  }
  return config;
}

TEST(ValidationTest, SharedSerialPortAllowsCallerSizedAndJoshuaWireAdapters) {
  for (bool jw_first : {false, true}) {
    for (uint32_t timeout : {0, 100, 500}) {
      SCOPED_TRACE(::testing::Message() << "jw_first=" << jw_first << " timeout=" << timeout);
      auto config = MakeMixedSerialConfig();
      auto* serial =
          config.mutable_robot()->mutable_boards(1)->mutable_comm()->mutable_serial_config();
      if (timeout == 0)
        serial->clear_exchange_timeout_ms();
      else
        serial->set_exchange_timeout_ms(timeout);
      if (jw_first)
        config.mutable_robot()->mutable_actions()->mutable_single_actions()->SwapElements(0, 1);
      const auto status = ValidateConfig(config);
      EXPECT_TRUE(status.ok()) << status;
    }
  }
}

TEST(ValidationTest, MixedSerialPortStillRequiresMatchingBaudrateAndSettleDelay) {
  auto config = MakeMixedSerialConfig();
  auto* serial = config.mutable_robot()->mutable_boards(1)->mutable_comm()->mutable_serial_config();
  serial->set_baudrate(9600);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  serial->set_baudrate(115200);
  serial->set_post_open_settle_ms(2000);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  serial->set_post_open_settle_ms(0);
  EXPECT_TRUE(ValidateConfig(config).ok());
}

TEST(ValidationTest, MixedSerialPortRequiresMatchingTimeoutsAmongJoshuaWireUsers) {
  auto config = MakeMixedSerialConfig();
  auto* robot = config.mutable_robot();
  auto third_board = robot->boards(1);
  third_board.set_name("third");
  third_board.mutable_comm()->mutable_serial_config()->clear_exchange_timeout_ms();
  *robot->add_boards() = third_board;
  auto third_action = robot->actions().single_actions(1);
  third_action.mutable_actuator()->set_actuator_name("third");
  third_action.mutable_actuator()->set_board_name("third");
  *robot->mutable_actions()->add_single_actions() = third_action;
  // A vendor consumer between JW consumers must not reset the recorded JW timeout.
  robot->mutable_actions()->mutable_single_actions()->SwapElements(0, 1);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  robot->mutable_boards(2)->mutable_comm()->mutable_serial_config()->set_exchange_timeout_ms(500);
  const auto status = ValidateConfig(config);
  EXPECT_TRUE(status.ok()) << status;
}

TEST(ValidationTest, RejectsDriverAndMeasurementMismatchBeforeResourceResolution) {
  auto config = MakeConfig();
  auto* sensor = config.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
  config.mutable_robot()->clear_boards();
  sensor->set_sensor_type(robot::perception::IMAGE);
  // InvalidArgument comes from the type mismatch, before board lookup (NotFound).
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  sensor->mutable_opencv_config()->set_fourcc("MJPG");
  EXPECT_TRUE(ValidateConfig(config).ok());
  sensor->set_sensor_type(robot::perception::POSITION);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  sensor->mutable_lds01_config();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, RejectsLidarWithoutByteStreamBeforeOpeningHardware) {
  auto config = MakeConfig();
  auto* sensor = config.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
  sensor->set_sensor_type(robot::perception::RANGE_SCAN);
  auto* lidar = sensor->mutable_lds01_config();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  lidar->mutable_comm()->set_transport_type(robot::comm::MESSAGE);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}
TEST(ValidationTest, RejectsLegacyTextConfig) {
  config::Config config;
  auto& robot = *config.mutable_robot();
  // Removed fields are unknown names and must fail during text parsing.
  EXPECT_FALSE(google::protobuf::TextFormat::ParseFromString(
      "perceptions { single_perceptions { perception_type: ENCODER } }", &robot));
}

config::Config MakeEthercatConfig() {
  auto config = MakeConfig();
  auto* b = config.mutable_robot()->mutable_boards(0);
  b->set_board_type(robot::board::AM243);
  b->set_protocol(robot::board::JOSHUA_WIRE);
  auto* c = b->mutable_comm();
  c->set_comm_type(robot::comm::ETHERCAT);
  c->set_transport_type(robot::comm::MESSAGE_AND_CYCLIC);
  auto* ec = c->mutable_ethercat_config();
  ec->set_interface_name("never-open-this-nic");
  ec->set_slave_index(1);
  ec->set_process_data_mode(robot::comm::ETHERCAT_PROCESS_DATA_MODE_SPLIT_LRD_LWR);
  auto* t = ec->mutable_timing();
  t->set_period_us(20000);
  t->set_process_timeout_us(1000);
  t->set_state_timeout_us(1000);
  t->set_operation_timeout_us(1000000);
  t->set_mailbox_step_budget_us(1000);
  t->set_scheduling_guard_us(1000);
  t->set_response_timeout_us(1000000);
  return config;
}

TEST(ValidationTest, EthercatRequiresExplicitEndpointProtocolAndFittingBudgets) {
  auto config = MakeEthercatConfig();
  EXPECT_TRUE(ValidateConfig(config).ok());
  auto* b = config.mutable_robot()->mutable_boards(0);
  b->mutable_comm()->mutable_ethercat_config()->mutable_timing()->clear_mailbox_step_budget_us();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  *b = MakeEthercatConfig().robot().boards(0);
  b->mutable_comm()->mutable_ethercat_config()->mutable_timing()->set_period_us(3000);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  *b = MakeEthercatConfig().robot().boards(0);
  b->mutable_comm()->mutable_ethercat_config()->set_slave_index(65536);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  *b = MakeEthercatConfig().robot().boards(0);
  b->clear_protocol();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  *b = MakeEthercatConfig().robot().boards(0);
  b->mutable_am243_config()->set_slave_index(1);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, EthercatRejectsDuplicateSlavesAndMixedNicPolicies) {
  auto config = MakeEthercatConfig();
  auto duplicate = config.robot().boards(0);
  duplicate.set_name("other");
  auto* b = config.mutable_robot()->add_boards();
  *b = duplicate;
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  b->mutable_comm()->mutable_ethercat_config()->set_slave_index(2);
  EXPECT_TRUE(ValidateConfig(config).ok());
  b->mutable_comm()->mutable_ethercat_config()->mutable_timing()->set_response_timeout_us(500000);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  b->mutable_comm()->set_transport_type(robot::comm::CYCLIC);
  b->clear_protocol();
  b->mutable_comm()->mutable_ethercat_config()->clear_slave_index();
  b->mutable_comm()->mutable_ethercat_config()->clear_timing();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, RetiredTiDemoConfigsAreRejectedWithoutHardware) {
  auto config = MakeEthercatConfig();
  auto* board = config.mutable_robot()->mutable_boards(0);
  board->clear_protocol();
  board->mutable_comm()->set_transport_type(robot::comm::CYCLIC);
  board->mutable_comm()->mutable_ethercat_config()->clear_timing();
  board->mutable_comm()->mutable_ethercat_config()->clear_slave_index();
  auto status = ValidateConfig(config);
  EXPECT_EQ(status.code(), absl::StatusCode::kInvalidArgument);
  EXPECT_NE(status.message().find("retired"), std::string::npos);
  config = MakeEthercatConfig();
  auto* actuator =
      config.mutable_robot()->mutable_actions()->add_single_actions()->mutable_actuator();
  actuator->set_motor_type(robot::action::MOTOR_TI_DEMO);
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  actuator->set_motor_type(robot::action::MOTOR_STEPPER_NEMA17);
  actuator->mutable_am243_ethercat_config();
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
}

TEST(ValidationTest, EthercatNicCannotBeSplitAcrossNodeProcesses) {
  auto config = MakeEthercatConfig();
  auto sensor = config.robot().perceptions().single_perceptions(0);
  sensor.mutable_node()->set_id(2);
  *config.mutable_robot()->mutable_perceptions()->add_single_perceptions() = sensor;
  EXPECT_EQ(ValidateConfig(config).code(), absl::StatusCode::kInvalidArgument);
  config.mutable_robot()
      ->mutable_perceptions()
      ->mutable_single_perceptions(1)
      ->mutable_node()
      ->set_id(1);
  EXPECT_TRUE(ValidateConfig(config).ok());
}

TEST(ValidationTest, PositionEndpointOnlyNeedsSupportedTypeAndRate) {
  auto config = MakeConfig();
  auto* pub = config.mutable_robot()
                  ->mutable_perceptions()
                  ->mutable_single_perceptions(0)
                  ->mutable_node()
                  ->add_publishers();
  pub->set_topic("joint/position");
  pub->set_publish_rate_hz(30);
  pub->set_ros2_data_type(ros2::data_type::FLOAT64);
  EXPECT_TRUE(ValidateConfig(config).ok());
  pub->set_ros2_data_type(ros2::data_type::JOINT_STATE);
  EXPECT_TRUE(ValidateConfig(config).ok());
  pub->set_ros2_data_type(ros2::data_type::IMAGE);
  EXPECT_FALSE(ValidateConfig(config).ok());
  pub->set_ros2_data_type(ros2::data_type::BOOL);
  EXPECT_FALSE(ValidateConfig(config).ok());
}
TEST(ValidationTest, JointStateValidatesStructureAndLeavesCapabilitiesToDriver) {
  robot::action::Actuator actuator;
  actuator.set_actuator_name("joint");
  ros2::node::Subscription sub;
  sub.set_topic("/joint_commands");
  sub.set_ros2_data_type(ros2::data_type::JOINT_STATE);
  actuator.set_motor_type(robot::action::MOTOR_TI_DEMO);
  EXPECT_TRUE(ros2_utils::ValidateActionMessageType(sub, actuator).ok());
  actuator.set_motor_type(robot::action::MOTOR_STEPPER_NEMA17);
  EXPECT_TRUE(ros2_utils::ValidateActionMessageType(sub, actuator).ok());
  actuator.clear_actuator_name();
  EXPECT_FALSE(ros2_utils::ValidateActionMessageType(sub, actuator).ok());
}
}  // namespace
}  // namespace config

namespace config {
namespace {
Config AudioConfig() {
  Config config;
  auto* sensor = config.mutable_robot()->mutable_perceptions()->add_single_perceptions();
  sensor->set_sensor_name("microphone");
  sensor->set_sensor_type(robot::perception::AUDIO);
  auto* node = sensor->mutable_node();
  node->set_node_type(ros2::node::AUDIO_PUBLISHER);
  node->set_id(10);
  auto* pub = node->add_publishers();
  pub->set_topic("/audio/pcm");
  pub->set_ros2_data_type(ros2::data_type::UINT8_MULTI_ARRAY);
  auto* audio = sensor->mutable_alsa_audio_config();
  audio->set_device("not-a-real-device");
  audio->set_sample_rate_hz(16000);
  audio->set_channels(1);
  audio->set_frames_per_chunk(320);
  return config;
}
TEST(AudioValidationTest, ValidatesWithoutOpeningMicrophone) {
  EXPECT_TRUE(ValidateConfig(AudioConfig()).ok());
}
TEST(AudioValidationTest, ValidatesCaptureBufferDurationWithoutDeviceAccess) {
  for (const auto duration_ms : {0u, 1u, 200u, 1000u, 1001u}) {
    auto config = AudioConfig();
    config.mutable_robot()
        ->mutable_perceptions()
        ->mutable_single_perceptions(0)
        ->mutable_alsa_audio_config()
        ->set_capture_buffer_duration_ms(duration_ms);
    EXPECT_EQ(ValidateConfig(config).ok(), duration_ms >= 1 && duration_ms <= 1000) << duration_ms;
  }
}
TEST(AudioValidationTest, RejectsInvalidFormatAndWireContract) {
  for (int failure = 0; failure < 9; ++failure) {
    auto config = AudioConfig();
    auto* sensor = config.mutable_robot()->mutable_perceptions()->mutable_single_perceptions(0);
    switch (failure) {
      case 0:
        sensor->mutable_alsa_audio_config()->set_device("");
        break;
      case 1:
        sensor->mutable_alsa_audio_config()->set_channels(0);
        break;
      case 2:
        sensor->mutable_alsa_audio_config()->set_sample_rate_hz(0);
        break;
      case 3:
        sensor->mutable_alsa_audio_config()->set_frames_per_chunk(16001);
        break;
      case 4:
        sensor->mutable_node()->mutable_publishers(0)->set_ros2_data_type(ros2::data_type::IMAGE);
        break;
      case 5:
        sensor->mutable_node()->mutable_publishers(0)->set_publish_rate_hz(50);
        break;
      case 6:
        sensor->mutable_node()->set_node_type(ros2::node::CAMERA_PUBLISHER);
        break;
      case 7:
        sensor->set_sensor_type(robot::perception::IMAGE);
        break;
      case 8:
        sensor->clear_alsa_audio_config();
        break;
    }
    EXPECT_FALSE(ValidateConfig(config).ok()) << failure;
  }
}
TEST(AudioValidationTest, RejectsDuplicateCaptureButAllowsTopicFanout) {
  auto config = AudioConfig();
  auto* sensors = config.mutable_robot()->mutable_perceptions();
  auto sensor = sensors->single_perceptions(0);
  auto* pub = sensors->mutable_single_perceptions(0)->mutable_node()->add_publishers();
  pub->set_topic("/audio/second");
  pub->set_ros2_data_type(ros2::data_type::UINT8_MULTI_ARRAY);
  EXPECT_TRUE(ValidateConfig(config).ok());
  *sensors->add_single_perceptions() = sensor;
  EXPECT_FALSE(ValidateConfig(config).ok());
}
}  // namespace
}  // namespace config

namespace config {
namespace {
TEST(ConfigGpioValidationTest, ValidatesWithoutHardwareAndRejectsCrossBoardAliases) {
  Config config;
  ASSERT_TRUE(google::protobuf::TextFormat::ParseFromString(R"pb(
                                                              robot {
                                                                boards {
                                                                  name: "gpio"
                                                                  board_type: HOST_GPIO
                                                                  host_gpio_config {
                                                                    profile_id: "raspberrypi/pi5"
                                                                    profile_version: 1
                                                                    pins {
                                                                      name: "switch"
                                                                      purpose: "panel switch"
                                                                      pin { header_pin: 11 }
                                                                      direction: DIGITAL_INPUT
                                                                    }
                                                                  }
                                                                }
                                                              }
                                                            )pb",
                                                            &config));
  EXPECT_TRUE(ValidateConfig(config).ok());
  auto copy = config.robot().boards(0);
  copy.set_name("other_name");
  copy.mutable_host_gpio_config()->mutable_pins(0)->mutable_pin()->set_signal("J8.GPIO17");
  *config.mutable_robot()->add_boards() = copy;
  EXPECT_FALSE(ValidateConfig(config).ok());
}
robot::board::Board GpioInput(const std::string& name, int position) {
  robot::board::Board board;
  board.set_name(name);
  board.set_board_type(robot::board::HOST_GPIO);
  auto* gpio = board.mutable_host_gpio_config();
  gpio->set_profile_id("raspberrypi/pi5");
  gpio->set_profile_version(1);
  auto* pin = gpio->add_pins();
  pin->set_name("switch");
  pin->set_purpose("panel switch");
  pin->set_direction(robot::board::DIGITAL_INPUT);
  pin->mutable_pin()->set_header_pin(position);
  return board;
}
TEST(ConfigGpioValidationTest, RejectsDuplicateNamesAcrossBoardTypesInEitherOrder) {
  Config config;
  auto* boards = config.mutable_robot()->mutable_boards();
  *boards->Add() = GpioInput("gpio", 11);
  *boards->Add() = GpioInput("gpio", 13);
  EXPECT_FALSE(ValidateConfig(config).ok());
  auto* other = boards->Mutable(1);
  other->clear_host_gpio_config();
  other->set_board_type(robot::board::MOCK);
  EXPECT_FALSE(ValidateConfig(config).ok());
  boards->SwapElements(0, 1);
  EXPECT_FALSE(ValidateConfig(config).ok());
  other->set_name("other");
  EXPECT_TRUE(ValidateConfig(config).ok());
}
TEST(ConfigGpioValidationTest, RequiresOneHostProfileAndSupportedBias) {
  Config config;
  auto* boards = config.mutable_robot()->mutable_boards();
  *boards->Add() = GpioInput("first", 11);
  *boards->Add() = GpioInput("second", 13);
  EXPECT_TRUE(ValidateConfig(config).ok());
  auto* gpio = boards->Mutable(0)->mutable_host_gpio_config();
  gpio->set_profile_id("nvidia/orin-nano-p3768");
  EXPECT_FALSE(ValidateConfig(config).ok());
  boards->RemoveLast();
  EXPECT_TRUE(ValidateConfig(config).ok());
  gpio->mutable_pins(0)->set_bias(robot::board::DIGITAL_BIAS_PULL_DOWN);
  EXPECT_FALSE(ValidateConfig(config).ok());
}
TEST(ConfigGpioValidationTest, RejectsGpioConfigOnAnotherBoardType) {
  Config c;
  auto* b = c.mutable_robot()->add_boards();
  b->set_board_type(robot::board::TEENSY41);
  b->mutable_host_gpio_config();
  EXPECT_FALSE(ValidateConfig(c).ok());
}
}  // namespace
}  // namespace config
