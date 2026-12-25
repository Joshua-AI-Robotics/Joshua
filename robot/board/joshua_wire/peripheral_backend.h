#pragma once
#include <functional>

#include "firmware/common/joshua_wire_peripheral.h"
#include "robot/board/interfaces/digital_pin.h"
#include "robot/board/peripheral/peripheral_backend.h"
namespace robot::board {
using PeripheralExchange = std::function<absl::StatusOr<std::vector<uint8_t>>(
    uint8_t, uint8_t, const std::vector<uint8_t>&)>;

std::shared_ptr<PeripheralBackend> MakeJoshuaWirePeripheralBackend(PeripheralExchange);
absl::StatusOr<std::shared_ptr<DigitalPin>> MakeJoshuaWireDigitalPin(const PeripheralResource&,
                                                                     PeripheralExchange);
}  // namespace robot::board
