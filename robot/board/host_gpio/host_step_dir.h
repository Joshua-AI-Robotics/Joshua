#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>

#include "robot/board/interfaces/board_channel.h"
#include "robot/board/interfaces/digital_pin.h"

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

class HostGpioBoard;

class HostStepDirChannel final : public BoardChannel {
 public:
  static absl::StatusOr<std::shared_ptr<HostStepDirChannel>> Create(
      HostStepDirResource resource,
      std::shared_ptr<DigitalPin> enable,
      std::shared_ptr<DigitalPin> step,
      std::shared_ptr<DigitalPin> direction);
  ~HostStepDirChannel() override;
  absl::Status Enable() override;
  absl::Status Disable() override;
  absl::Status SetTarget(TargetMode mode, float value) override;
  absl::StatusOr<ChannelFeedback> ReadFeedback() override;

 private:
  friend class HostGpioBoard;
  explicit HostStepDirChannel(std::unique_ptr<internal::HostStepDirPulse> pulse);
  absl::Status Close();
  void RequestStop();
  void Run();
  std::unique_ptr<internal::HostStepDirPulse> pulse_;
  std::mutex mutex_;
  std::condition_variable changed_;
  std::thread worker_;
  std::atomic<bool> stop_requested_{false};
  bool pulse_closed_ = false;
  absl::Status close_status_;
};

}  // namespace robot::board
