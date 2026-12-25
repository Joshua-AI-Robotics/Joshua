#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>

#include "robot/board/interfaces/board_channel.h"
#include "robot/board/interfaces/digital_pin.h"
#include "robot/board/pin/step_dir_resource.h"

namespace robot::board {

namespace internal {

class HostStepDirPulse {
 public:
  using TimePoint = std::chrono::steady_clock::time_point;
  using Clock = std::function<TimePoint()>;

  HostStepDirPulse(HostStepDirResource resource,
                   std::shared_ptr<DigitalPin> enable,
                   std::shared_ptr<DigitalPin> step,
                   std::shared_ptr<DigitalPin> direction,
                   Clock clock);
  absl::Status Enable();
  absl::Status Disable();
  absl::Status SetTarget(TargetMode mode, float value);
  absl::Status Service();
  absl::Status Close();
  absl::Status Fail(absl::Status status);
  absl::Status status() const;
  int32_t position() const;
  std::optional<TimePoint> deadline() const;

 private:
  absl::Status StopOutputs();
  absl::StatusOr<TimePoint> Now();
  absl::Status CheckLateness(TimePoint now) const;
  absl::Status RaiseStep();
  HostStepDirResource resource_;
  std::shared_ptr<DigitalPin> enable_;
  std::shared_ptr<DigitalPin> step_;
  std::shared_ptr<DigitalPin> direction_;
  Clock clock_;
  std::optional<TimePoint> last_now_;
  std::optional<TimePoint> deadline_;
  TimePoint low_ready_{};
  TimePoint direction_hold_ready_{};
  TimePoint direction_ready_{};
  TimePoint next_rise_{};
  int32_t position_ = 0;
  int32_t target_ = 0;
  bool enabled_ = false;
  bool high_ = false;
  bool positive_ = false;
  bool direction_known_ = false;
  bool closed_ = false;
  absl::Status fault_;
};

}  // namespace internal

// The board owns the worker. Retained BoardChannel handles keep only the
// synchronization state and closed pulse engine alive.
class HostStepDirScheduler {
 public:
  HostStepDirScheduler();
  ~HostStepDirScheduler();
  absl::Status Start(const std::vector<HostStepDirResource>& channels,
                     const std::map<std::string, std::shared_ptr<DigitalPin>>& pins);
  absl::StatusOr<std::shared_ptr<BoardChannel>> Open(uint32_t index) const;
  absl::Status Close();

 private:
  struct State;
  class Channel;
  void Run();
  void StopLocked();
  std::shared_ptr<State> state_;
  std::map<uint32_t, std::shared_ptr<Channel>> channels_;
  std::thread worker_;
  absl::Status close_status_;
};
}  // namespace robot::board
