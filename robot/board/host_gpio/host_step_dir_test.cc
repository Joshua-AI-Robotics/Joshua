#include "robot/board/host_gpio/host_step_dir.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

#include "gtest/gtest.h"

namespace robot::board {
namespace {

using Pulse = internal::HostStepDirPulse;
using TimePoint = Pulse::TimePoint;

TimePoint At(int64_t us) {
  return TimePoint(std::chrono::microseconds(us));
}

struct Event {
  std::string name;
  bool value;
  int64_t us;
};

class TestPin final : public DigitalPin {
 public:
  TestPin(PinResource resource, std::string name, TimePoint* clock, std::vector<Event>* events)
      : resource_(std::move(resource)), name_(std::move(name)), clock_(clock), events_(events) {}
  const PinResource& resource() const override {
    return resource_;
  }
  absl::StatusOr<bool> Read() override {
    return value;
  }
  absl::Status Write(bool next) override {
    events_->push_back(
        {name_,
         next,
         std::chrono::duration_cast<std::chrono::microseconds>(clock_->time_since_epoch())
             .count()});
    if (throw_write) throw std::runtime_error("GPIO failed");
    if (fail_write) return absl::UnavailableError("GPIO failed");
    value = next;
    if (next) *clock_ += std::chrono::microseconds(write_delay_us);
    return absl::OkStatus();
  }
  bool value = false;
  bool fail_write = false;
  bool throw_write = false;
  int64_t write_delay_us = 0;

 private:
  PinResource resource_;
  std::string name_;
  TimePoint* clock_;
  std::vector<Event>* events_;
};

class HostStepDirTest : public ::testing::Test {
 protected:
  void SetUp() override {
    Board board;
    board.set_name("stepper");
    board.set_board_type(HOST_GPIO);
    auto* host = board.mutable_host_gpio_config();
    host->set_profile_id("raspberrypi/pi5");
    host->set_profile_version(1);
    host->mutable_software_step_dir()->set_direction_setup_us(1000);
    host->mutable_software_step_dir()->set_maximum_lateness_us(50000);
    auto* channel = board.add_channels();
    channel->set_drive(STEP_DIR);
    channel->mutable_step_dir()->set_max_pulse_rate_hz(100);
    channel->mutable_step_dir()->set_step_pulse_width_us(1000);
    channel->mutable_step_dir()->set_enable_active_low(true);
    channel->mutable_step_dir_wiring()->mutable_step()->set_header_pin(11);
    channel->mutable_step_dir_wiring()->mutable_direction()->set_header_pin(13);
    channel->mutable_step_dir_wiring()->mutable_enable()->set_header_pin(15);
    auto resources = ResolveHostStepDirChannels(board);
    ASSERT_TRUE(resources.ok()) << resources.status();
    resource = resources->front();
    enable = std::make_shared<TestPin>(resource.enable, "enable", &now, &events);
    step = std::make_shared<TestPin>(resource.step, "step", &now, &events);
    direction = std::make_shared<TestPin>(resource.direction, "direction", &now, &events);
    Reset();
  }
  void Reset() {
    pulse = std::make_unique<Pulse>(resource, enable, step, direction, [this] {
      if (clock_failure) throw std::runtime_error("elapsed clock failed");
      return now;
    });
  }
  absl::Status Tick(int64_t us) {
    now = At(us);
    return pulse->Service();
  }
  void Start(float target) {
    ASSERT_TRUE(pulse->Enable().ok());
    ASSERT_TRUE(pulse->SetTarget(TargetMode::kPosition, target).ok());
  }
  size_t Rises() const {
    return std::count_if(
        events.begin(), events.end(), [](const auto& e) { return e.name == "step" && e.value; });
  }
  HostStepDirResource resource;
  TimePoint now = At(0);
  bool clock_failure = false;
  std::vector<Event> events;
  std::shared_ptr<TestPin> enable;
  std::shared_ptr<TestPin> step;
  std::shared_ptr<TestPin> direction;
  std::unique_ptr<Pulse> pulse;
};

TEST_F(HostStepDirTest, FailedSchedulerStartupDoesNotExposeEarlierChannels) {
  HostStepDirScheduler scheduler;
  auto invalid = resource;
  invalid.index = resource.index + 1;
  invalid.config.set_max_pulse_rate_hz(0);
  const std::map<std::string, std::shared_ptr<DigitalPin>> pins{
      {resource.enable.identity(), enable},
      {resource.step.identity(), step},
      {resource.direction.identity(), direction},
  };
  EXPECT_EQ(scheduler.Start({resource, invalid}, pins).code(), absl::StatusCode::kInvalidArgument);
  EXPECT_EQ(scheduler.Open(resource.index).status().code(), absl::StatusCode::kFailedPrecondition);
  EXPECT_FALSE(enable->value);
  EXPECT_TRUE(events.empty());
  EXPECT_TRUE(scheduler.Close().ok());
}

TEST_F(HostStepDirTest, AppliesSetupAndPulseWidthsAndStopsAtExactCount) {
  Start(2);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(999).ok());
  EXPECT_EQ(Rises(), 0);
  ASSERT_TRUE(Tick(1000).ok());
  EXPECT_TRUE(direction->value);
  ASSERT_TRUE(Tick(1999).ok());
  EXPECT_EQ(Rises(), 0);
  ASSERT_TRUE(Tick(2000).ok());
  EXPECT_EQ(pulse->position(), 1);
  ASSERT_TRUE(Tick(2999).ok());
  EXPECT_TRUE(step->value);
  ASSERT_TRUE(Tick(3000).ok());
  EXPECT_FALSE(step->value);
  ASSERT_TRUE(Tick(11999).ok());
  EXPECT_EQ(Rises(), 1);
  ASSERT_TRUE(Tick(12000).ok());
  EXPECT_EQ(pulse->position(), 2);
  ASSERT_TRUE(Tick(13000).ok());
  ASSERT_TRUE(Tick(1000000).ok());
  EXPECT_EQ(Rises(), 2);
  EXPECT_FALSE(pulse->deadline().has_value());
}

TEST_F(HostStepDirTest, WaitsAfterIoCompletionAndNeverCatchesUpWithBursts) {
  step->write_delay_us = 7000;
  Start(2);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  ASSERT_TRUE(Tick(2000).ok());
  EXPECT_EQ(now, At(9000));
  ASSERT_TRUE(Tick(9999).ok());
  EXPECT_TRUE(step->value);
  ASSERT_TRUE(Tick(10000).ok());
  EXPECT_FALSE(step->value);
  ASSERT_TRUE(Tick(18999).ok());
  EXPECT_EQ(Rises(), 1);
  ASSERT_TRUE(Tick(19000).ok());
  EXPECT_EQ(Rises(), 2);
}

TEST_F(HostStepDirTest, ReversalFinishesPulseThenHoldsAndSetsDirection) {
  Start(10);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  ASSERT_TRUE(Tick(2000).ok());
  ASSERT_TRUE(pulse->SetTarget(TargetMode::kPosition, -1).ok());
  ASSERT_TRUE(Tick(3000).ok());
  EXPECT_TRUE(direction->value);
  ASSERT_TRUE(Tick(12000).ok());
  EXPECT_FALSE(direction->value);
  EXPECT_EQ(pulse->position(), 1);
  ASSERT_TRUE(Tick(12999).ok());
  EXPECT_EQ(pulse->position(), 1);
  ASSERT_TRUE(Tick(13000).ok());
  EXPECT_EQ(pulse->position(), 0);
  ASSERT_TRUE(Tick(14000).ok());
  ASSERT_TRUE(Tick(23000).ok());
  EXPECT_EQ(pulse->position(), -1);
}

TEST_F(HostStepDirTest, ReenableRetainsRateLimitAfterCompletedPulse) {
  Start(1);
  ASSERT_TRUE(Tick(1000).ok());
  ASSERT_TRUE(Tick(2000).ok());
  ASSERT_TRUE(Tick(3000).ok());
  ASSERT_TRUE(pulse->Disable().ok());
  Start(2);
  for (auto t : {4000, 5000, 11999}) {
    ASSERT_TRUE(Tick(t).ok());
    EXPECT_EQ(Rises(), 1);
  }
  ASSERT_TRUE(Tick(12000).ok());
  EXPECT_EQ(Rises(), 2);
}

TEST_F(HostStepDirTest, ForcedFallRestartsLowHoldWithoutWaitingToDisable) {
  resource.config.set_step_pulse_width_us(5000);
  Reset();
  Start(1);
  ASSERT_TRUE(Tick(1000).ok());
  ASSERT_TRUE(Tick(2000).ok());
  ASSERT_TRUE(step->value);
  now = At(10000);  // No service since the rise.
  ASSERT_TRUE(pulse->Disable().ok());
  EXPECT_FALSE(step->value);
  EXPECT_FALSE(enable->value);
  Start(2);
  for (auto t : {11000, 12000, 14999}) {
    ASSERT_TRUE(Tick(t).ok());
    EXPECT_EQ(Rises(), 1);
  }
  ASSERT_TRUE(Tick(15000).ok());
  ASSERT_TRUE(Tick(16000).ok());
  EXPECT_EQ(Rises(), 2);
}

TEST_F(HostStepDirTest, DisableStopsEnableFirstAndDoesNotResumeOldTarget) {
  Start(100);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  ASSERT_TRUE(Tick(2000).ok());
  const auto before = events.size();
  ASSERT_TRUE(pulse->Disable().ok());
  ASSERT_GE(events.size(), before + 2);
  EXPECT_EQ(events[before].name, "enable");
  EXPECT_FALSE(events[before].value);
  EXPECT_EQ(events[before + 1].name, "step");
  EXPECT_FALSE(step->value);
  ASSERT_TRUE(pulse->Enable().ok());
  ASSERT_TRUE(Tick(1000000).ok());
  EXPECT_EQ(Rises(), 1);
  ASSERT_TRUE(pulse->Close().ok());
  EXPECT_FALSE(pulse->Enable().ok());
  EXPECT_FALSE(pulse->SetTarget(TargetMode::kPosition, 0).ok());
  EXPECT_TRUE(pulse->Close().ok());
}

TEST_F(HostStepDirTest, LateServiceAndLongIoFaultWithoutAnotherEdgeOrRetry) {
  Start(100);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  ASSERT_TRUE(Tick(2000).ok());
  EXPECT_EQ(Tick(53001).code(), absl::StatusCode::kDeadlineExceeded);
  EXPECT_FALSE(enable->value);
  EXPECT_FALSE(step->value);
  const auto count = Rises();
  EXPECT_FALSE(Tick(54000).ok());
  EXPECT_FALSE(pulse->Enable().ok());
  EXPECT_EQ(Rises(), count);
  now = At(0);
  Reset();
  step->write_delay_us = 60000;
  Start(2);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  EXPECT_EQ(Tick(2000).code(), absl::StatusCode::kDeadlineExceeded);
  EXPECT_FALSE(enable->value);
  EXPECT_FALSE(step->value);
}

TEST_F(HostStepDirTest, ClockPauseDoesNotFabricateEdgesAndFailuresNeverFallBack) {
  Start(2);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  for (int i = 0; i < 5; ++i) ASSERT_TRUE(Tick(1000).ok());
  EXPECT_EQ(Rises(), 0);
  ASSERT_TRUE(Tick(2000).ok());
  clock_failure = true;
  EXPECT_EQ(pulse->Service().code(), absl::StatusCode::kUnavailable);
  EXPECT_FALSE(enable->value);
  EXPECT_FALSE(step->value);
  clock_failure = false;
  EXPECT_FALSE(Tick(3000).ok());
  EXPECT_EQ(Rises(), 1);
}

TEST_F(HostStepDirTest, BackwardsElapsedClockAndOutputFailuresLatch) {
  Start(2);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  EXPECT_EQ(Tick(999).code(), absl::StatusCode::kDataLoss);
  EXPECT_FALSE(enable->value);
  now = At(0);
  Reset();
  Start(2);
  ASSERT_TRUE(Tick(0).ok());
  ASSERT_TRUE(Tick(1000).ok());
  step->throw_write = true;
  EXPECT_EQ(Tick(2000).code(), absl::StatusCode::kUnknown);
  EXPECT_FALSE(enable->value);
  const auto before = events.size();
  EXPECT_FALSE(pulse->Service().ok());
  EXPECT_EQ(events.size(), before);
  EXPECT_EQ(pulse->position(), 0);
}

TEST_F(HostStepDirTest, InvalidModesTargetsAndTimingNeverProduceMotion) {
  EXPECT_FALSE(pulse->SetTarget(TargetMode::kPosition, 1).ok());
  ASSERT_TRUE(pulse->Enable().ok());
  const auto before = events.size();
  EXPECT_FALSE(pulse->SetTarget(TargetMode::kVelocity, 1).ok());
  EXPECT_FALSE(pulse->SetTarget(TargetMode::kTorque, 1).ok());
  for (float value : {std::numeric_limits<float>::quiet_NaN(),
                      std::numeric_limits<float>::infinity(),
                      2147483648.0f})
    EXPECT_FALSE(pulse->SetTarget(TargetMode::kPosition, value).ok());
  EXPECT_EQ(events.size(), before);
  ASSERT_TRUE(pulse->Disable().ok());
  resource.config.set_max_pulse_rate_hz(4000);
  Reset();
  const auto invalid_before = events.size();
  EXPECT_FALSE(pulse->Enable().ok());
  EXPECT_EQ(events.size(), invalid_before);
}

TEST_F(HostStepDirTest, SeparateChannelsKeepIndependentPulseCounts) {
  auto second_enable = std::make_shared<TestPin>(resource.enable, "enable2", &now, &events);
  auto second_step = std::make_shared<TestPin>(resource.step, "step2", &now, &events);
  auto second_direction =
      std::make_shared<TestPin>(resource.direction, "direction2", &now, &events);
  Pulse second(resource, second_enable, second_step, second_direction, [this] { return now; });
  Start(1);
  ASSERT_TRUE(second.Enable().ok());
  ASSERT_TRUE(second.SetTarget(TargetMode::kPosition, -2).ok());
  for (int64_t us : {0, 1000, 2000, 3000, 12000, 13000}) {
    now = At(us);
    ASSERT_TRUE(pulse->Service().ok());
    ASSERT_TRUE(second.Service().ok());
  }
  EXPECT_EQ(pulse->position(), 1);
  EXPECT_EQ(second.position(), -2);
  ASSERT_TRUE(pulse->Close().ok());
  ASSERT_TRUE(second.Close().ok());
}

TEST_F(HostStepDirTest, RoundsPulseIntervalsUpRatherThanExceedingConfiguredRate) {
  resource.config.set_max_pulse_rate_hz(33);
  Reset();
  Start(2);
  for (int64_t us : {0, 1000, 2000, 3000}) ASSERT_TRUE(Tick(us).ok());
  ASSERT_TRUE(Tick(32303).ok());
  EXPECT_EQ(Rises(), 1);
  ASSERT_TRUE(Tick(32304).ok());
  EXPECT_EQ(Rises(), 2);
}

TEST_F(HostStepDirTest, ExecutesEsp32PulseSettingsWithTwentyMicrosecondHolds) {
  resource.config.set_max_pulse_rate_hz(4000);
  resource.config.set_step_pulse_width_us(20);
  resource.timing.set_direction_setup_us(20);
  Reset();
  Start(3);
  for (int64_t us : {0, 19, 20, 39}) ASSERT_TRUE(Tick(us).ok());
  EXPECT_EQ(Rises(), 0);
  ASSERT_TRUE(Tick(40).ok());
  ASSERT_TRUE(Tick(59).ok());
  EXPECT_TRUE(step->value);
  ASSERT_TRUE(Tick(60).ok());
  EXPECT_FALSE(step->value);
  ASSERT_TRUE(Tick(289).ok());
  EXPECT_EQ(Rises(), 1);
  ASSERT_TRUE(Tick(290).ok());
  ASSERT_TRUE(Tick(310).ok());
  ASSERT_TRUE(Tick(539).ok());
  EXPECT_EQ(Rises(), 2);
  ASSERT_TRUE(Tick(540).ok());
  ASSERT_TRUE(Tick(560).ok());
  EXPECT_EQ(pulse->position(), 3);
  EXPECT_EQ(Rises(), 3);
  EXPECT_FALSE(pulse->deadline().has_value());
}

TEST_F(HostStepDirTest, DirectionHoldRestrictsReversalWithoutSlowingSameDirectionPulses) {
  resource.config.set_max_pulse_rate_hz(4000);
  resource.config.set_step_pulse_width_us(20);
  Reset();
  Start(3);
  for (int64_t us : {0, 1000, 2000, 2020, 2250, 2270}) ASSERT_TRUE(Tick(us).ok());
  EXPECT_EQ(pulse->position(), 2);
  ASSERT_TRUE(pulse->SetTarget(TargetMode::kPosition, -1).ok());
  ASSERT_TRUE(Tick(2500).ok());
  ASSERT_TRUE(Tick(3269).ok());
  EXPECT_TRUE(direction->value);
  ASSERT_TRUE(Tick(3270).ok());
  EXPECT_FALSE(direction->value);
  ASSERT_TRUE(Tick(4269).ok());
  EXPECT_EQ(pulse->position(), 2);
  ASSERT_TRUE(Tick(4270).ok());
  EXPECT_EQ(pulse->position(), 1);
}

}  // namespace
}  // namespace robot::board
