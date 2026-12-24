#pragma once
#include "robot/board/pin/pin_resource.h"
namespace robot::board {
inline constexpr uint32_t kHostStepDirMaximumPulseRateHz = 4000;
inline constexpr uint32_t kHostStepDirMinimumPulseWidthUs = 20;

struct HostStepDirResource {
  uint32_t index;
  StepDirConfig config;
  HostSoftwareStepDirConfig timing;
  PinResource enable;
  PinResource step;
  PinResource direction;
};

bool HostStepDirTimingSupported(const StepDirConfig& config,
                                const HostSoftwareStepDirConfig& timing);
absl::StatusOr<std::vector<HostStepDirResource>> ResolveHostStepDirChannels(const Board& config);

absl::StatusOr<std::vector<PinResource>> ResolveHostPins(const Board&,
                                                         const std::vector<HostStepDirResource>&);
}  // namespace robot::board
