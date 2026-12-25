#include "robot/board/host_gpio/host_step_dir.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

#include "utils/joshua_runtime.h"
#include "utils/status_macros.h"

namespace robot::board {
namespace {

absl::Status Write(const std::shared_ptr<DigitalPin>& pin, bool value) {
  if (!pin) return absl::InvalidArgumentError("STEP/DIR pin is missing");
  try {
    return pin->Write(value);
  } catch (...) {
    return absl::UnknownError("STEP/DIR GPIO write threw; output state is uncertain");
  }
}

}  // namespace

namespace internal {

HostStepDirPulse::HostStepDirPulse(HostStepDirResource resource,
                                   std::shared_ptr<DigitalPin> enable,
                                   std::shared_ptr<DigitalPin> step,
                                   std::shared_ptr<DigitalPin> direction,
                                   Clock clock)
    : resource_(std::move(resource)),
      enable_(std::move(enable)),
      step_(std::move(step)),
      direction_(std::move(direction)),
      clock_(std::move(clock)) {
  if (!HostStepDirTimingSupported(resource_.config, resource_.timing) || !enable_ || !step_ ||
      !direction_ || !clock_)
    fault_ = absl::InvalidArgumentError("Unsupported host STEP/DIR timing or missing pins/clock");
}

absl::Status HostStepDirPulse::status() const {
  if (!fault_.ok()) return fault_;
  return closed_ ? absl::FailedPreconditionError("Host STEP/DIR channel is closed")
                 : absl::OkStatus();
}

absl::StatusOr<HostStepDirPulse::TimePoint> HostStepDirPulse::Now() {
  try {
    const auto now = clock_();
    if (last_now_ && now < *last_now_)
      return absl::DataLossError("Local STEP/DIR elapsed clock moved backwards");
    last_now_ = now;
    return now;
  } catch (...) {
    return absl::UnavailableError("Local STEP/DIR elapsed clock failed");
  }
}

absl::Status HostStepDirPulse::StopOutputs() {
  const bool falling = high_;
  enabled_ = false;
  high_ = false;
  direction_known_ = false;
  target_ = position_;
  deadline_.reset();
  auto result = Write(enable_, false);
  result.Update(Write(step_, false));
  if (falling && result.ok()) {
    const auto completed = Now();
    if (!completed.ok()) return completed.status();
    low_ready_ = *completed + std::chrono::microseconds(resource_.config.step_pulse_width_us());
    direction_hold_ready_ =
        *completed + std::chrono::microseconds(resource_.timing.direction_setup_us());
  }
  return result;
}

absl::Status HostStepDirPulse::Fail(absl::Status status) {
  if (fault_.ok()) fault_ = std::move(status);
  fault_.Update(StopOutputs());
  return fault_;
}

absl::Status HostStepDirPulse::Enable() {
  ABSL_RETURN_IF_ERROR(status());
  if (enabled_) return absl::OkStatus();
  const auto started = Now();
  if (!started.ok()) return Fail(started.status());
  auto result = Write(step_, false);
  if (result.ok()) result = Write(enable_, true);
  if (!result.ok()) return Fail(result);
  const auto now = Now();
  if (!now.ok()) return Fail(now.status());
  if (*now - *started > std::chrono::microseconds(resource_.timing.maximum_lateness_us()))
    return Fail(absl::DeadlineExceededError("Host STEP/DIR enable I/O exceeded lateness budget"));
  enabled_ = true;
  high_ = false;
  direction_known_ = false;
  target_ = position_;
  // Re-arming clears the target, but cannot shorten a prior edge's
  // minimum low time or the interval between consecutive rising edges.
  low_ready_ =
      std::max(low_ready_, *now + std::chrono::microseconds(resource_.timing.direction_setup_us()));
  deadline_.reset();
  return absl::OkStatus();
}

absl::Status HostStepDirPulse::Disable() {
  if (closed_) return fault_;
  auto result = StopOutputs();
  if (!result.ok()) return Fail(result);
  return fault_;
}

absl::Status HostStepDirPulse::Close() {
  if (closed_) return fault_;
  auto result = Disable();
  closed_ = true;
  return result;
}

absl::Status HostStepDirPulse::SetTarget(TargetMode mode, float value) {
  ABSL_RETURN_IF_ERROR(status());
  if (mode != TargetMode::kPosition)
    return absl::UnimplementedError("Host software STEP/DIR supports position targets only");
  if (!std::isfinite(value) || static_cast<double>(value) < std::numeric_limits<int32_t>::min() ||
      static_cast<double>(value) > std::numeric_limits<int32_t>::max())
    return absl::OutOfRangeError("Host STEP/DIR target must be a finite signed 32-bit step count");
  if (!enabled_) return absl::FailedPreconditionError("Host STEP/DIR channel is disabled");
  target_ = static_cast<int32_t>(std::llround(value));
  if (!high_ && target_ == position_) {
    deadline_.reset();
  } else if (!deadline_) {
    const auto now = Now();
    if (!now.ok()) return Fail(now.status());
    deadline_ = *now;
  }
  return absl::OkStatus();
}

absl::Status HostStepDirPulse::RaiseStep() {
  const auto result = Write(step_, true);
  if (!result.ok())
    return Fail(absl::UnknownError("STEP rising edge outcome is uncertain: " + result.ToString()));
  high_ = true;
  position_ += positive_ ? 1 : -1;
  const auto now = Now();
  if (!now.ok()) return Fail(now.status());
  const auto timing = CheckLateness(*now);
  if (!timing.ok()) return Fail(timing);
  deadline_ = *now + std::chrono::microseconds(resource_.config.step_pulse_width_us());
  const auto rate = resource_.config.max_pulse_rate_hz();
  next_rise_ = *now + std::chrono::microseconds((1000000 + rate - 1) / rate);
  return absl::OkStatus();
}

absl::Status HostStepDirPulse::Service() {
  ABSL_RETURN_IF_ERROR(status());
  if (!enabled_ || !deadline_) return absl::OkStatus();
  const auto observed = Now();
  if (!observed.ok()) return Fail(observed.status());
  const auto now = *observed;
  if (now < *deadline_) return absl::OkStatus();
  const auto timing = CheckLateness(now);
  if (!timing.ok()) return Fail(timing);
  if (high_) {
    const auto result = Write(step_, false);
    if (!result.ok()) return Fail(result);
    high_ = false;
    const auto completed = Now();
    if (!completed.ok()) return Fail(completed.status());
    const auto timing = CheckLateness(*completed);
    if (!timing.ok()) return Fail(timing);
    low_ready_ = *completed + std::chrono::microseconds(resource_.config.step_pulse_width_us());
    direction_hold_ready_ =
        *completed + std::chrono::microseconds(resource_.timing.direction_setup_us());
    if (position_ == target_)
      deadline_.reset();
    else
      deadline_ = std::max(low_ready_, next_rise_);
    return absl::OkStatus();
  }
  if (position_ == target_) {
    deadline_.reset();
    return absl::OkStatus();
  }
  if (now < low_ready_) {
    deadline_ = low_ready_;
    return absl::OkStatus();
  }
  const bool positive = target_ > position_;
  if (!direction_known_ || positive != positive_) {
    if (now < direction_hold_ready_) {
      deadline_ = direction_hold_ready_;
      return absl::OkStatus();
    }
    const auto result = Write(direction_, positive);
    if (!result.ok()) return Fail(result);
    positive_ = positive;
    direction_known_ = true;
    const auto completed = Now();
    if (!completed.ok()) return Fail(completed.status());
    const auto timing = CheckLateness(*completed);
    if (!timing.ok()) return Fail(timing);
    direction_ready_ =
        *completed + std::chrono::microseconds(resource_.timing.direction_setup_us());
    deadline_ = std::max(direction_ready_, next_rise_);
    return absl::OkStatus();
  }
  const auto ready = std::max({low_ready_, direction_ready_, next_rise_});
  if (now < ready) {
    deadline_ = ready;
    return absl::OkStatus();
  }
  return RaiseStep();
}

absl::Status HostStepDirPulse::CheckLateness(TimePoint now) const {
  if (deadline_ &&
      now - *deadline_ > std::chrono::microseconds(resource_.timing.maximum_lateness_us()))
    return absl::DeadlineExceededError("Host STEP/DIR service exceeded configured lateness");
  return absl::OkStatus();
}

int32_t HostStepDirPulse::position() const {
  return position_;
}

std::optional<HostStepDirPulse::TimePoint> HostStepDirPulse::deadline() const {
  return deadline_;
}

}  // namespace internal

struct HostStepDirScheduler::State {
  std::mutex mutex;
  std::condition_variable changed;
  bool stopping = false;
  bool started = false;
  // Interrupt a short unlocked spin on commands as well as shutdown.
  std::atomic<uint64_t> generation{0};
  void Wake() {
    ++generation;
    changed.notify_one();
  }
};

class HostStepDirScheduler::Channel final : public BoardChannel {
 public:
  Channel(std::shared_ptr<State> state,
          const HostStepDirResource& resource,
          std::shared_ptr<DigitalPin> enable,
          std::shared_ptr<DigitalPin> step,
          std::shared_ptr<DigitalPin> direction)
      : pulse(resource,
              std::move(enable),
              std::move(step),
              std::move(direction),
              [] { return std::chrono::steady_clock::now(); }),
        state_(std::move(state)) {}
  absl::Status Enable() override {
    return Command([&] { return pulse.Enable(); });
  }
  absl::Status Disable() override {
    std::lock_guard lock(state_->mutex);
    auto status = pulse.Disable();
    state_->Wake();
    return status;
  }
  absl::Status SetTarget(TargetMode mode, float value) override {
    return Command([&] { return pulse.SetTarget(mode, value); });
  }
  absl::StatusOr<ChannelFeedback> ReadFeedback() override {
    std::lock_guard lock(state_->mutex);
    ABSL_RETURN_IF_ERROR(pulse.status());
    return ChannelFeedback{static_cast<float>(pulse.position()), 0.0f, 0, false};
  }
  internal::HostStepDirPulse pulse;

 private:
  template <class Fn>
  absl::Status Command(Fn fn) {
    std::lock_guard lock(state_->mutex);
    ABSL_RETURN_IF_ERROR(pulse.status());
    if (state_->stopping) return absl::FailedPreconditionError("STEP/DIR is closing");
    auto status = fn();
    state_->Wake();
    return status;
  }
  std::shared_ptr<State> state_;
};

HostStepDirScheduler::HostStepDirScheduler() : state_(std::make_shared<State>()) {}
HostStepDirScheduler::~HostStepDirScheduler() {
  joshua::RunCleanup("host STEP/DIR close", [this] { Close().IgnoreError(); });
}
absl::Status HostStepDirScheduler::Start(
    const std::vector<HostStepDirResource>& channels,
    const std::map<std::string, std::shared_ptr<DigitalPin>>& pins) {
  std::lock_guard lock(state_->mutex);
  if (!channels_.empty() || state_->started || state_->stopping)
    return absl::FailedPreconditionError("STEP/DIR scheduler already used");
  for (const auto& resource : channels) {
    auto enable = pins.find(resource.enable.identity());
    auto step = pins.find(resource.step.identity());
    auto direction = pins.find(resource.direction.identity());
    if (enable == pins.end() || step == pins.end() || direction == pins.end())
      return absl::InvalidArgumentError("Missing acquired STEP/DIR pin");
    auto channel = std::make_shared<Channel>(
        state_, resource, enable->second, step->second, direction->second);
    ABSL_RETURN_IF_ERROR(channel->pulse.status());
    if (!channels_.emplace(resource.index, std::move(channel)).second)
      return absl::InvalidArgumentError("Duplicate STEP/DIR channel");
  }
  if (!channels_.empty()) {
    try {
      worker_ = joshua::StartWorker("host STEP/DIR", [this] { Run(); });
    } catch (...) {
      return absl::ResourceExhaustedError("Cannot start board STEP/DIR scheduler");
    }
  }
  state_->started = true;
  return absl::OkStatus();
}

absl::StatusOr<std::shared_ptr<BoardChannel>> HostStepDirScheduler::Open(uint32_t index) const {
  std::lock_guard lock(state_->mutex);
  if (!state_->started || state_->stopping)
    return absl::FailedPreconditionError("STEP/DIR scheduler is not running");
  if (channels_.empty()) return absl::UnimplementedError("No host STEP/DIR channels configured");
  auto it = channels_.find(index);
  if (it == channels_.end()) return absl::NotFoundError("Host STEP/DIR channel is undeclared");
  return std::static_pointer_cast<BoardChannel>(it->second);
}

void HostStepDirScheduler::StopLocked() {
  if (state_->stopping) return;
  state_->stopping = true;
  state_->Wake();
  for (auto& [index, channel] : channels_) {
    const auto status = channel->pulse.Close();
    if (status.ok()) continue;
    const auto message = "channel " + std::to_string(index) + ": " + std::string(status.message());
    close_status_ = close_status_.ok()
                        ? absl::Status(status.code(), message)
                        : absl::Status(close_status_.code(),
                                       std::string(close_status_.message()) + "; " + message);
  }
}

absl::Status HostStepDirScheduler::Close() {
  {
    std::lock_guard lock(state_->mutex);
    StopLocked();
  }
  if (worker_.joinable()) worker_.join();
  return close_status_;
}

void HostStepDirScheduler::Run() {
  std::unique_lock lock(state_->mutex);
  try {
    while (!state_->stopping) {
      std::optional<internal::HostStepDirPulse::TimePoint> next;
      // One edge per channel per pass prevents a busy axis starving its peers.
      for (auto& [index, channel] : channels_) {
        auto status = channel->pulse.Service();
        if (!status.ok()) joshua::ThrowIfError(status);
        auto deadline = channel->pulse.deadline();
        if (deadline && (!next || *deadline < *next)) next = deadline;
      }
      const auto generation = state_->generation.load();
      auto changed = [&] { return state_->stopping || state_->generation.load() != generation; };
      if (!next) {
        state_->changed.wait(lock, changed);
        continue;
      }
      const auto spin = *next - std::chrono::microseconds(250);
      if (std::chrono::steady_clock::now() < spin) {
        state_->changed.wait_until(lock, spin, changed);
        continue;
      }
      lock.unlock();
      while (state_->generation.load() == generation && std::chrono::steady_clock::now() < *next) {
      }
      lock.lock();
    }
  } catch (...) {
    StopLocked();
    throw;
  }
}
}  // namespace robot::board
