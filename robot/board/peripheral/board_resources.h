#pragma once
#include "robot/board/pin/peripheral_resource.h"
#include "robot/board/pin/step_dir_resource.h"

namespace robot::board {
struct BoardResources {
  Board config;
  const PinProfile* profile = nullptr;
  std::vector<PinResource> pins;
  std::vector<PeripheralResource> peripherals;
  std::vector<HostStepDirResource> channels;
};
absl::StatusOr<BoardResources> ResolveBoardResources(const Board&);
}  // namespace robot::board
