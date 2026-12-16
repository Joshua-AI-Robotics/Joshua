#pragma once

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <limits>
#include <memory>
#include <mutex>
#include <set>
#include <string>

#include "robot/action/interfaces/action_interface.h"
#include "robot/action/proto/action.pb.h"
#include "utils/robot_time.h"

namespace robot::action {

// Transport/ROS-independent admission and lifecycle. Calls are serialized across
// all subscriptions of one actuator; no command or enable is ever retried.
class ControlGate {
 public:
  using Clock = std::chrono::steady_clock;
  enum class ShutdownMode { kDisable, kParkIfEnabled };
  enum class State { kDisabled, kEnabled, kStopped, kFault, kClosed };
  ControlGate(std::shared_ptr<ActionInterface> action,
              const ControlPolicy& policy,
              std::set<std::string> sources)
      : action_(std::move(action)),
        sources_(std::move(sources)),
        source_(policy.initial_source().empty() ? "default" : policy.initial_source()),
        timeout_(policy.has_command_timeout_ms() ? policy.command_timeout_ms() : 1000),
        max_age_ns_(int64_t(policy.max_input_age_ms()) * 1000000) {}
  ~ControlGate() {
    Shutdown().IgnoreError();
  }

  absl::Status Initialize() {
    std::lock_guard lock(mutex_);
    if (!sources_.count(source_) || timeout_.count() <= 0 || timeout_.count() > INT32_MAX)
      return absl::InvalidArgumentError("Invalid control policy/source");
    return DisableLocked(State::kDisabled);
  }
  absl::Status Enable(Clock::time_point now, int64_t ros_now_ns = 0) {
    std::string selected;
    {
      std::lock_guard lock(mutex_);
      selected = source_;
    }
    ActionPacket packet;
    packet.set_preset(PRESET_ENABLE_TORQUE);
    return Execute(selected, packet, ros_now_ns, now);
  }
  absl::Status Disable(Clock::time_point now) {
    std::lock_guard lock(mutex_);
    if (state_ == State::kClosed) return absl::UnavailableError("Actuator is closed");
    return DisableCommandLocked(now);
  }
  absl::Status Execute(const std::string& source,
                       const ActionPacket& packet,
                       int64_t ros_now_ns,
                       Clock::time_point now) {
    std::lock_guard lock(mutex_);
    if (state_ == State::kClosed) return absl::UnavailableError("Actuator is closed");
    if (!sources_.count(source)) return absl::PermissionDeniedError("Unknown command source");
    if (packet.has_preset() && packet.preset() == PRESET_DISABLE_TORQUE)
      return DisableCommandLocked(now);
    if (source != source_) return absl::PermissionDeniedError("Inactive command source");
    if (stop_epoch_.load() != recovered_stop_epoch_ || state_ == State::kStopped ||
        state_ == State::kFault)
      return absl::FailedPreconditionError("Explicit disabled recovery is required");
    if (state_ == State::kEnabled && now >= deadline_) {
      DisableLocked(State::kStopped).IgnoreError();
      return absl::DeadlineExceededError("Command lease expired");
    }
    if (packet.has_preset() && packet.preset() == PRESET_ENABLE_TORQUE) {
      if (state_ == State::kEnabled)
        return absl::OkStatus();  // Enable cannot renew a command lease.
      auto status = action_->SetAction(packet);
      if (!status.ok()) return FaultLocked(status);
      source_epoch_ns_ = std::max(source_epoch_ns_, ros_now_ns);
      last_stamp_ = -std::numeric_limits<double>::infinity();
      state_ = State::kEnabled;
      deadline_ = now + timeout_;
      return status;
    }
    if (!packet.has_joint()) return absl::InvalidArgumentError("Expected motion or enable/disable");
    if (state_ != State::kEnabled) return absl::FailedPreconditionError("Actuator is disabled");
    if (max_age_ns_) {
      const double stamp = packet.timestamp();
      if (!std::isfinite(stamp) || ros_now_ns <= 0 ||
          stamp <= joshua::RobotTimeFromUnixNanoseconds(0) ||
          stamp > joshua::RobotTimeFromUnixNanoseconds(ros_now_ns) ||
          stamp < joshua::RobotTimeFromUnixNanoseconds(ros_now_ns - max_age_ns_) ||
          stamp < joshua::RobotTimeFromUnixNanoseconds(source_epoch_ns_) || stamp <= last_stamp_)
        return absl::DeadlineExceededError("Stale, future, duplicate or prior-source input");
    }
    auto status = action_->SetAction(packet);
    if (!status.ok()) return FaultLocked(status);
    if (max_age_ns_) last_stamp_ = packet.timestamp();
    deadline_ = now + timeout_;
    return status;
  }
  absl::Status Poll(Clock::time_point now) {
    std::lock_guard lock(mutex_);
    if (state_ == State::kEnabled && now >= deadline_) return DisableLocked(State::kStopped);
    return absl::OkStatus();
  }
  // Admission only: no command lock or driver I/O. A bus owner can interlock
  // every actuator before dispatching its independent board emergency stop.
  uint64_t RequestStop() {
    std::lock_guard lock(stop_mutex_);
    const auto epoch = stop_epoch_.load() + 1;
    pending_stops_.insert(epoch);
    stop_epoch_.store(epoch);
    return epoch;
  }
  // Finish only the caller's request after its stop work has completed. This
  // releases a pending-operation barrier, not the explicit recovery latch.
  absl::Status CompleteStopRequest(uint64_t epoch) {
    std::lock_guard lock(stop_mutex_);
    if (!pending_stops_.erase(epoch))
      return absl::InvalidArgumentError("Unknown or completed stop request");
    return absl::OkStatus();
  }
  absl::Status Stop(bool output_already_disabled = false) {
    const auto epoch = RequestStop();
    std::lock_guard lock(mutex_);
    if (state_ == State::kClosed) {
      CompleteStopRequest(epoch).IgnoreError();
      return absl::UnavailableError("Actuator is closed");
    }
    absl::Status status;
    if (output_already_disabled)
      state_ = State::kStopped;
    else
      status = DisableLocked(State::kStopped);
    status.Update(CompleteStopRequest(epoch));
    return status;
  }
  absl::Status Recover(int64_t ros_now_ns) {
    std::lock_guard lock(mutex_);
    if (state_ == State::kEnabled || state_ == State::kClosed)
      return absl::FailedPreconditionError("Disable/stop before recovery");
    uint64_t epoch;
    {
      std::lock_guard lock(stop_mutex_);
      if (!pending_stops_.empty())
        return absl::FailedPreconditionError("Wait for every pending stop before recovery");
      epoch = stop_epoch_.load();
    }
    source_epoch_ns_ = ros_now_ns;
    last_stamp_ = -std::numeric_limits<double>::infinity();
    auto status = DisableLocked(State::kDisabled);
    if (status.ok()) recovered_stop_epoch_ = epoch;
    return status;
  }
  absl::Status SelectSource(const std::string& source, int64_t ros_now_ns) {
    std::lock_guard lock(mutex_);
    if (state_ != State::kDisabled)
      return absl::FailedPreconditionError("Select source only while disabled");
    if (stop_epoch_.load() != recovered_stop_epoch_)
      return absl::FailedPreconditionError("Explicit disabled recovery is required");
    if (!sources_.count(source)) return absl::InvalidArgumentError("Unknown source");
    source_ = source;
    source_epoch_ns_ = ros_now_ns;
    last_stamp_ = -std::numeric_limits<double>::infinity();
    return absl::OkStatus();
  }
  absl::Status Shutdown(ShutdownMode mode = ShutdownMode::kDisable) {
    std::lock_guard lock(mutex_);
    if (state_ == State::kClosed) return absl::OkStatus();
    absl::Status status;
    if (mode == ShutdownMode::kParkIfEnabled && state_ == State::kEnabled &&
        Clock::now() < deadline_ && stop_epoch_.load() == recovered_stop_epoch_) {
      status = action_->Teardown();
      if (!status.ok()) status.Update(DisableLocked(State::kClosed));
    } else {
      status = DisableLocked(State::kClosed);
    }
    state_ = State::kClosed;  // Retained callbacks can never revive this generation.
    return status;
  }
  State state() const {
    std::lock_guard lock(mutex_);
    if (state_ != State::kClosed && state_ != State::kFault &&
        stop_epoch_.load() != recovered_stop_epoch_)
      return State::kStopped;
    return state_;
  }

 private:
  absl::Status DisableCommandLocked(Clock::time_point now) {
    if (state_ != State::kEnabled) return DisableLocked(state_);
    return DisableLocked(now >= deadline_ ? State::kStopped : State::kDisabled);
  }
  absl::Status DisableLocked(State next) {
    state_ = next;  // Interlock before issuing the possibly failing output operation.
    ActionPacket packet;
    packet.set_preset(PRESET_DISABLE_TORQUE);
    auto status = action_->SetAction(packet);
    if (!status.ok()) state_ = State::kFault;
    return status;
  }
  absl::Status FaultLocked(absl::Status cause) {
    DisableLocked(State::kFault).IgnoreError();
    return cause;
  }
  std::shared_ptr<ActionInterface> action_;
  const std::set<std::string> sources_;
  std::string source_;
  std::chrono::milliseconds timeout_;
  int64_t max_age_ns_, source_epoch_ns_ = 0;
  double last_stamp_ = -std::numeric_limits<double>::infinity();
  Clock::time_point deadline_{};
  mutable std::mutex mutex_;
  std::atomic<uint64_t> stop_epoch_{0};
  std::mutex stop_mutex_;  // Never held across driver I/O or while acquiring mutex_.
  std::set<uint64_t> pending_stops_;
  uint64_t recovered_stop_epoch_ = 0;
  State state_ = State::kDisabled;
};
}  // namespace robot::action
