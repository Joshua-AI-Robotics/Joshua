#pragma once
#include "firmware/common/joshua_wire_peripheral.h"
#include "robot/board/pin/peripheral_resource.h"
namespace robot::board {
absl::StatusOr<jw_peripheral_config_t> PeripheralConfig(const PeripheralResource&);
absl::Status ValidateNativePeripherals(const PinProfile&, const std::vector<PeripheralResource>&);
}  // namespace robot::board
