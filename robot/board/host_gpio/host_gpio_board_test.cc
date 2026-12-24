#include "robot/board/host_gpio/host_gpio_board.h"

#include <algorithm>
#include <cmath>
#include <condition_variable>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

#include "gtest/gtest.h"
#include "utils/joshua_runtime.h"

namespace robot::board {
namespace {
struct State {
  std::mutex mutex;
  std::condition_variable changed;
  std::vector<std::string> events;
  int fail_request = -1;
  bool fail_read = false;
  bool fail_write = false;
  std::string fail_write_pin;
  bool fail_platform = false;
  int requests = 0;
};
class Line final : public GpioLine {
 public:
  Line(std::shared_ptr<State> state, std::string name, bool value)
      : state_(std::move(state)), name_(std::move(name)), value_(value) {}
  ~Line() override {
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->events.push_back("release " + name_);
  }
  absl::StatusOr<bool> Read() override {
    std::lock_guard<std::mutex> lock(state_->mutex);
    if (state_->fail_read) return absl::DataLossError("read failed");
    return value_;
  }
  absl::Status Write(bool value) override {
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->events.push_back("write " + name_ + (value ? " 1" : " 0"));
    state_->changed.notify_all();
    if (state_->fail_write || state_->fail_write_pin == name_)
      return absl::UnavailableError("disconnected");
    value_ = value;
    return absl::OkStatus();
  }

 private:
  std::shared_ptr<State> state_;
  std::string name_;
  bool value_;
};
class Backend final : public GpioBackend {
 public:
  std::shared_ptr<State> state = std::make_shared<State>();
  absl::Status CheckPlatform(const PinProfile&) override {
    if (state->fail_platform) return absl::FailedPreconditionError("wrong platform");
    return absl::OkStatus();
  }
  absl::StatusOr<std::unique_ptr<GpioLine>> Request(const PinResource& pin) override {
    std::lock_guard<std::mutex> lock(state->mutex);
    if (state->requests++ == state->fail_request) return absl::AlreadyExistsError("busy");
    state->events.push_back("acquire " + pin.config.name());
    return std::unique_ptr<GpioLine>(
        new Line(state, pin.config.name(), pin.config.initial_value()));
  }
};
Board Config() {
  Board b;
  b.set_name("local");
  b.set_board_type(HOST_GPIO);
  auto* c = b.mutable_host_gpio_config();
  c->set_profile_id("raspberrypi/pi5");
  c->set_profile_version(1);
  for (auto [name, n] :
       std::vector<std::pair<std::string, int>>{{"led", 11}, {"relay", 13}, {"switch", 15}}) {
    auto* p = c->add_pins();
    p->set_name(name);
    p->set_purpose("test " + name);
    p->mutable_pin()->set_header_pin(n);
    p->set_direction(name == "switch" ? DIGITAL_INPUT : DIGITAL_OUTPUT);
    if (p->direction() == DIGITAL_OUTPUT) {
      p->set_initial_value(true);
      p->set_shutdown_value(false);
    }
  }
  return b;
}
TEST(HostGpioBoardTest, SharesHandlesAndInvalidatesOnTeardown) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(Config()).ok());
  auto pin = board.OpenDigitalPin("led");
  ASSERT_TRUE(pin.ok());
  EXPECT_EQ((*board.OpenDigitalPin("led")).get(), pin->get());
  EXPECT_EQ((*pin)->resource().config.purpose(), "test led");
  ASSERT_TRUE((*pin)->Read().ok());
  EXPECT_TRUE(*(*pin)->Read());
  EXPECT_TRUE((*pin)->Write(false).ok());
  EXPECT_FALSE(*(*pin)->Read());
  auto input = board.OpenDigitalPin("switch");
  ASSERT_TRUE(input.ok());
  EXPECT_FALSE((*input)->Write(true).ok());
  EXPECT_FALSE(board.OpenDigitalPin("missing").ok());
  EXPECT_EQ(board.OpenChannel(0).status().code(), absl::StatusCode::kUnimplemented);
  ASSERT_TRUE(board.Teardown().ok());
  EXPECT_FALSE((*pin)->Read().ok());
  EXPECT_FALSE((*pin)->Write(true).ok());
  EXPECT_FALSE(board.Init(Config()).ok());
  EXPECT_TRUE(board.Teardown().ok());
  const auto& e = backend->state->events;
  EXPECT_EQ(std::vector<std::string>(e.end() - 5, e.end()),
            (std::vector<std::string>{
                "release switch", "write relay 0", "release relay", "write led 0", "release led"}));
}
TEST(HostGpioBoardTest, PartialAcquisitionUnwindsInReverseOrder) {
  auto backend = std::make_shared<Backend>();
  backend->state->fail_request = 2;
  HostGpioBoard board(backend);
  EXPECT_EQ(board.Init(Config()).code(), absl::StatusCode::kAlreadyExists);
  EXPECT_FALSE(board.OpenDigitalPin("led").ok());
  EXPECT_EQ(backend->state->events,
            (std::vector<std::string>{"acquire led",
                                      "acquire relay",
                                      "write relay 0",
                                      "release relay",
                                      "write led 0",
                                      "release led"}));
}
TEST(HostGpioBoardTest, InvalidConfigAndWrongPlatformNeverAcquire) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  auto c = Config();
  c.mutable_host_gpio_config()->mutable_pins(2)->mutable_pin()->set_header_pin(1);
  EXPECT_FALSE(board.Init(c).ok());
  EXPECT_EQ(backend->state->requests, 0);
  backend->state->fail_platform = true;
  EXPECT_FALSE(board.Init(Config()).ok());
  EXPECT_EQ(backend->state->requests, 0);
}
TEST(HostGpioBoardTest, ShutdownAttemptsAllPinsAndPreservesFailures) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(Config()).ok());
  backend->state->fail_write = true;
  const auto status = board.EmergencyStop();
  EXPECT_FALSE(status.ok());
  EXPECT_NE(status.message().find("GPIO 'relay'"), std::string::npos);
  EXPECT_NE(status.message().find("GPIO 'led'"), std::string::npos);
  EXPECT_EQ(board.Teardown(), status);
  EXPECT_EQ(backend->state->events.back(), "release led");
  EXPECT_EQ(backend->state->events.size(), 8);
}
TEST(HostGpioBoardTest, FailedReadRetainsFailedShutdownWrite) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(Config()).ok());
  auto led = board.OpenDigitalPin("led");
  ASSERT_TRUE(led.ok());
  backend->state->fail_read = true;
  backend->state->fail_write = true;
  const auto status = (*led)->Read().status();
  EXPECT_EQ(status.code(), absl::StatusCode::kDataLoss);
  EXPECT_NE(status.message().find("read: read failed"), std::string::npos);
  EXPECT_NE(status.message().find("shutdown write: disconnected"), std::string::npos);
  EXPECT_EQ(backend->state->events.back(), "release led");
  backend->state->fail_write = false;
  EXPECT_EQ(board.Teardown(), status);
}
TEST(HostGpioBoardTest, UnsupportedOrinBiasFailsBeforeAnyRequest) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  auto config = Config();
  auto* gpio = config.mutable_host_gpio_config();
  gpio->set_profile_id("nvidia/orin-nano-p3768");
  gpio->mutable_pins(2)->set_bias(DIGITAL_BIAS_PULL_UP);
  EXPECT_EQ(board.Init(config).code(), absl::StatusCode::kInvalidArgument);
  EXPECT_EQ(backend->state->requests, 0);
  gpio->mutable_pins(2)->set_bias(DIGITAL_BIAS_AS_IS);
  EXPECT_TRUE(board.Init(config).ok());
  EXPECT_EQ(backend->state->requests, 3);
}
TEST(HostGpioBoardTest, IoFailureLatchesAndDestructorReleasesOtherPins) {
  auto backend = std::make_shared<Backend>();
  std::shared_ptr<DigitalPin> retained;
  {
    HostGpioBoard board(backend);
    ASSERT_TRUE(board.Init(Config()).ok());
    retained = *board.OpenDigitalPin("led");
    backend->state->fail_write = true;
    EXPECT_FALSE(retained->Write(true).ok());
    backend->state->fail_write = false;
    EXPECT_FALSE(retained->Write(true).ok());
  }
  EXPECT_FALSE(retained->Read().ok());
  EXPECT_EQ(backend->state->events.back(), "release relay");
}

Board MotorConfig() {
  Board b;
  b.set_name("host_motor");
  b.set_board_type(HOST_GPIO);
  auto* host = b.mutable_host_gpio_config();
  host->set_profile_id("raspberrypi/pi5");
  host->set_profile_version(1);
  host->mutable_software_step_dir()->set_direction_setup_us(1000);
  host->mutable_software_step_dir()->set_maximum_lateness_us(50000);
  auto* channel = b.add_channels();
  channel->set_index(7);
  channel->set_drive(STEP_DIR);
  channel->mutable_step_dir()->set_max_pulse_rate_hz(100);
  channel->mutable_step_dir()->set_step_pulse_width_us(1000);
  channel->mutable_step_dir()->set_enable_active_low(true);
  channel->mutable_step_dir_wiring()->mutable_enable()->set_header_pin(15);
  channel->mutable_step_dir_wiring()->mutable_step()->set_header_pin(11);
  channel->mutable_step_dir_wiring()->mutable_direction()->set_header_pin(13);
  return b;
}

TEST(HostGpioBoardTest, OwnsMotorPinsAndWorkerAndInvalidatesRetainedChannel) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(MotorConfig()).ok());
  ASSERT_EQ(backend->state->events.front(), "acquire $stepdir.7.enable");
  EXPECT_FALSE(board.OpenDigitalPin("$stepdir.7.step").ok());
  auto channel = board.OpenChannel(7);
  ASSERT_TRUE(channel.ok());
  EXPECT_EQ(channel->get(), board.OpenChannel(7)->get());
  EXPECT_FALSE(board.OpenChannel(0).ok());
  ASSERT_TRUE((*channel)->Enable().ok());
  ASSERT_TRUE((*channel)->SetTarget(TargetMode::kPosition, 0).ok());
  ASSERT_TRUE((*channel)->ReadFeedback().ok());
  ASSERT_TRUE(board.Teardown().ok());
  EXPECT_FALSE((*channel)->Enable().ok());
  EXPECT_FALSE((*channel)->SetTarget(TargetMode::kPosition, 10).ok());
  EXPECT_FALSE((*channel)->ReadFeedback().ok());
  EXPECT_TRUE(board.Teardown().ok());
}

TEST(HostGpioBoardTest, InvalidMotorTimingNeverAcquiresAnyPin) {
  auto backend = std::make_shared<Backend>();
  HostGpioBoard board(backend);
  auto config = MotorConfig();
  config.mutable_channels(0)->mutable_step_dir()->set_max_pulse_rate_hz(4000);
  EXPECT_FALSE(board.Init(config).ok());
  EXPECT_EQ(backend->state->requests, 0);
}

TEST(HostGpioBoardTest, PositionTargetsReachWorkerAndProduceOnlyRequestedRisingEdges) {
  auto backend = std::make_shared<Backend>();
  auto config = MotorConfig();
  config.mutable_host_gpio_config()->mutable_software_step_dir()->set_maximum_lateness_us(1000000);
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(config).ok());
  auto channel = board.OpenChannel(7);
  ASSERT_TRUE(channel.ok());
  ASSERT_TRUE((*channel)->Enable().ok());
  ASSERT_TRUE((*channel)->SetTarget(TargetMode::kPosition, 3).ok());
  {
    std::unique_lock<std::mutex> lock(backend->state->mutex);
    ASSERT_TRUE(backend->state->changed.wait_for(lock, std::chrono::seconds(2), [&] {
      return std::count(backend->state->events.begin(),
                        backend->state->events.end(),
                        "write $stepdir.7.step 1") == 3;
    }));
  }
  auto feedback = (*channel)->ReadFeedback();
  ASSERT_TRUE(feedback.ok());
  EXPECT_EQ(feedback->position, 3);
  EXPECT_FALSE(feedback->velocity_valid);
  ASSERT_TRUE(board.Teardown().ok());
  EXPECT_EQ(
      std::count(
          backend->state->events.begin(), backend->state->events.end(), "write $stepdir.7.step 1"),
      3);
}

TEST(HostGpioBoardTest, SharedSchedulerAndPartialStartupKeepOutputsDisabled) {
  auto backend = std::make_shared<Backend>();
  auto config = MotorConfig();
  auto* second = config.add_channels();
  *second = config.channels(0);
  second->set_index(8);
  second->mutable_step_dir_wiring()->mutable_enable()->set_header_pin(22);
  second->mutable_step_dir_wiring()->mutable_step()->set_header_pin(16);
  second->mutable_step_dir_wiring()->mutable_direction()->set_header_pin(18);
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(config).ok());
  auto a = board.OpenChannel(7);
  auto b = board.OpenChannel(8);
  ASSERT_TRUE(a.ok());
  ASSERT_TRUE(b.ok());
  ASSERT_TRUE((*a)->Enable().ok());
  ASSERT_TRUE((*b)->Enable().ok());
  ASSERT_TRUE((*a)->SetTarget(TargetMode::kPosition, 3).ok());
  ASSERT_TRUE((*b)->SetTarget(TargetMode::kPosition, -2).ok());
  {
    std::unique_lock lock(backend->state->mutex);
    const auto& events = backend->state->events;
    ASSERT_TRUE(backend->state->changed.wait_for(lock, std::chrono::seconds(2), [&] {
      return std::count(events.begin(), events.end(), "write $stepdir.7.step 1") == 3 &&
             std::count(events.begin(), events.end(), "write $stepdir.8.step 1") == 2;
    }));
  }
  EXPECT_EQ((*a)->ReadFeedback()->position, 3);
  EXPECT_EQ((*b)->ReadFeedback()->position, -2);
  ASSERT_TRUE(board.EmergencyStop().ok());
  EXPECT_FALSE((*a)->Enable().ok());
  EXPECT_FALSE((*b)->Enable().ok());
  backend = std::make_shared<Backend>();
  backend->state->fail_request = 4;
  HostGpioBoard failed(backend);
  EXPECT_FALSE(failed.Init(config).ok());
  EXPECT_EQ(backend->state->events.back(), "release $stepdir.7.enable");
}

TEST(HostGpioBoardTest, ShutdownDuringWorkerStartupIdleAndMotion) {
  for (int cycle = 0; cycle < 64; ++cycle) {
    auto backend = std::make_shared<Backend>();
    HostGpioBoard board(backend);
    ASSERT_TRUE(board.Init(MotorConfig()).ok());
    auto channel = board.OpenChannel(7);
    ASSERT_TRUE(channel.ok());
    if (cycle % 2) {
      ASSERT_TRUE((*channel)->Enable().ok());
      ASSERT_TRUE((*channel)->SetTarget(TargetMode::kPosition, 100).ok());
    }
    ASSERT_TRUE(board.Teardown().ok());
    EXPECT_FALSE((*channel)->Enable().ok());
  }
}
TEST(HostGpioBoardTest, WorkerFailureRequestsShutdownAndRetainsUncertainEdgeFault) {
  auto backend = std::make_shared<Backend>();
  auto config = MotorConfig();
  HostGpioBoard board(backend);
  ASSERT_TRUE(board.Init(config).ok());
  auto channel = board.OpenChannel(7);
  ASSERT_TRUE(channel.ok());
  ASSERT_TRUE((*channel)->Enable().ok());
  {
    std::lock_guard<std::mutex> lock(backend->state->mutex);
    backend->state->fail_write_pin = "$stepdir.7.step";
  }
  ASSERT_TRUE((*channel)->SetTarget(TargetMode::kPosition, 2).ok());
  {
    std::unique_lock<std::mutex> lock(backend->state->mutex);
    ASSERT_TRUE(backend->state->changed.wait_for(lock, std::chrono::seconds(2), [&] {
      return std::find(backend->state->events.begin(),
                       backend->state->events.end(),
                       "release $stepdir.7.step") != backend->state->events.end();
    }));
  }
  EXPECT_EQ((*channel)->ReadFeedback().status().code(), absl::StatusCode::kUnknown);
  EXPECT_EQ((*channel)->Enable().code(), absl::StatusCode::kUnknown);
  EXPECT_EQ(board.Teardown().code(), absl::StatusCode::kUnknown);
  EXPECT_EQ(board.Teardown().code(), absl::StatusCode::kUnknown);
  EXPECT_TRUE(joshua::ShutdownRequested());
  EXPECT_EQ((*channel)->SetTarget(TargetMode::kPosition, 0).code(), absl::StatusCode::kUnknown);
}
}  // namespace
}  // namespace robot::board
