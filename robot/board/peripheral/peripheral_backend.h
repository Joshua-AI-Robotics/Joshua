#pragma once
#include <memory>
#include <string>
#include <vector>

#include "robot/board/interfaces/board_interface.h"
#include "robot/board/pin/peripheral_resource.h"
namespace robot::board {
class PeripheralBackend {
 public:
  virtual ~PeripheralBackend() = default;
  virtual absl::StatusOr<std::shared_ptr<PwmOutput>> Pwm(const PeripheralResource&) = 0;
  virtual absl::StatusOr<std::shared_ptr<robot::comm::SpiTransport>> Spi(
      const PeripheralResource&) = 0;
  virtual absl::StatusOr<std::shared_ptr<robot::comm::I2cTransport>> I2c(
      const PeripheralResource&) = 0;
  virtual absl::StatusOr<std::shared_ptr<robot::comm::ByteStream>> Uart(
      const PeripheralResource&) = 0;
};
}  // namespace robot::board
