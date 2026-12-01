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
  enabled_ = false;
  high_ = false;
  direction_known_ = false;
  target_ = position_;
  deadline_.reset();
  auto result = Write(enable_, false);
  result.Update(Write(step_, false));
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
  low_ready_ = *now + std::chrono::microseconds(resource_.timing.direction_setup_us());
  next_rise_ = low_ready_;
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

HostStepDirChannel::HostStepDirChannel(std::unique_ptr<internal::HostStepDirPulse> pulse)
    : pulse_(std::move(pulse)) {}

absl::StatusOr<std::shared_ptr<HostStepDirChannel>> HostStepDirChannel::Create(
    HostStepDirResource resource,
    std::shared_ptr<DigitalPin> enable,
    std::shared_ptr<DigitalPin> step,
    std::shared_ptr<DigitalPin> direction) {
  auto pulse = std::make_unique<internal::HostStepDirPulse>(
      std::move(resource), std::move(enable), std::move(step), std::move(direction), [] {
        return std::chrono::steady_clock::now();
      });
  ABSL_RETURN_IF_ERROR(pulse->status());
  auto channel = std::shared_ptr<HostStepDirChannel>(new HostStepDirChannel(std::move(pulse)));
  try {
    channel->worker_ =
        joshua::StartWorker("host STEP/DIR", [owner = channel.get()] { owner->Run(); });
  } catch (...) {
    return absl::ResourceExhaustedError("Cannot start host STEP/DIR worker");
  }
  return channel;
}

HostStepDirChannel::~HostStepDirChannel() {
  joshua::RunCleanup("host STEP/DIR close", [this] { Close().IgnoreError(); });
}

absl::Status HostStepDirChannel::Enable() {
  std::lock_guard<std::mutex> lock(mutex_);
  ABSL_RETURN_IF_ERROR(pulse_->status());
  if (stop_requested_) return absl::FailedPreconditionError("Host STEP/DIR is closing");
  auto result = pulse_->Enable();
  changed_.notify_all();
  return result;
}

absl::Status HostStepDirChannel::Disable() {
  std::lock_guard<std::mutex> lock(mutex_);
  auto result = pulse_->Disable();
  changed_.notify_all();
  return result;
}

absl::Status HostStepDirChannel::SetTarget(TargetMode mode, float value) {
  std::lock_guard<std::mutex> lock(mutex_);
  ABSL_RETURN_IF_ERROR(pulse_->status());
  if (stop_requested_) return absl::FailedPreconditionError("Host STEP/DIR is closing");
  auto result = pulse_->SetTarget(mode, value);
  changed_.notify_all();
  return result;
}

absl::StatusOr<ChannelFeedback> HostStepDirChannel::ReadFeedback() {
  std::lock_guard<std::mutex> lock(mutex_);
  ABSL_RETURN_IF_ERROR(pulse_->status());
  return ChannelFeedback{static_cast<float>(pulse_->position()), 0.0f, 0, false};
}

absl::Status HostStepDirChannel::Close() {
  RequestStop();
  if (worker_.joinable()) worker_.join();
  std::lock_guard<std::mutex> lock(mutex_);
  if (!pulse_closed_) {
    close_status_ = pulse_->Close();
    pulse_closed_ = true;
  }
  return close_status_;
}

void HostStepDirChannel::RequestStop() {
  stop_requested_.store(true);
  changed_.notify_all();
}

void HostStepDirChannel::Run() {
  try {
    std::unique_lock<std::mutex> lock(mutex_);
    while (!stop_requested_) {
      const auto status = pulse_->Service();
      if (!status.ok()) joshua::ThrowIfError(status);
      const auto deadline = pulse_->deadline();
      if (!deadline) {
        changed_.wait(lock, [this] {
          return stop_requested_ || pulse_->deadline().has_value() || !pulse_->status().ok();
        });
      } else {
        const auto spin_start = *deadline - std::chrono::microseconds(250);
        if (std::chrono::steady_clock::now() < spin_start) {
          changed_.wait_until(lock, spin_start);
        } else {
          lock.unlock();
          while (!stop_requested_ && std::chrono::steady_clock::now() < *deadline) {
          }
          lock.lock();
        }
      }
    }
    close_status_ = pulse_->Close();
    pulse_closed_ = true;
  } catch (...) {
    const auto error = std::current_exception();
    {
      std::lock_guard<std::mutex> lock(mutex_);
      pulse_->Fail(absl::InternalError("Host STEP/DIR worker failed")).IgnoreError();
      close_status_ = pulse_->Close();
      pulse_closed_ = true;
      stop_requested_.store(true);
    }
    std::rethrow_exception(error);
  }
}

}  // namespace robot::board
