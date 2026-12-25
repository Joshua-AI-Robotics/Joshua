#include "robot/board/peripheral/board_resources.h"

#include <utility>

#include "robot/board/joshua_wire/peripheral_codec.h"
#include "robot/comm/linux_bus/bus_validation.h"
#include "robot/comm/serial/serial_config_validation.h"
#include "utils/status_macros.h"

namespace robot::board {
namespace {
absl::Status ValidateSettings(const PinProfile& profile, const BoardPeripheral& c) {
  const bool host = profile.backend == PinBackend::kLinux;
  if (c.has_spi()) {
    const auto& p = c.spi();
    ABSL_RETURN_IF_ERROR(robot::comm::ValidateSpiSettings(p.settings(), !host));
    if (host ? p.bus_index() != 0 : p.bus_index() >= profile.spi_count)
      return absl::InvalidArgumentError("Unsupported SPI bus index");
  } else if (c.has_i2c()) {
    const auto& p = c.i2c();
    ABSL_RETURN_IF_ERROR(robot::comm::ValidateI2cSettings(p.settings(), !host));
    if (host ? p.bus_index() != 0 : p.bus_index() >= profile.i2c_count)
      return absl::InvalidArgumentError("Unsupported I2C bus index");
  } else if (c.has_uart()) {
    const auto& p = c.uart();
    const auto& settings = p.settings();
    if ((host && (p.bus_index() || p.controller().empty())) ||
        (!host &&
         (p.bus_index() < 1 || p.bus_index() > profile.uart_count || !settings.port().empty() ||
          !p.controller().empty() || settings.has_io_policy())))
      return absl::InvalidArgumentError(
          "UART requires Linux controller selector or supported MCU bus");
    if (!settings.baudrate() || settings.baudrate() > 4000000 ||
        settings.message_adapter() != robot::comm::SERIAL_MESSAGE_ADAPTER_UNSPECIFIED ||
        settings.has_exchange_timeout_ms() || settings.has_frame_policy() ||
        settings.post_open_settle_ms())
      return absl::InvalidArgumentError(
          "Peripheral UART requires raw 8N1 settings without framing/reset settling");
    if (host) {
      robot::comm::Comm serial;
      serial.set_comm_type(robot::comm::SERIAL);
      serial.set_transport_type(robot::comm::BYTE_STREAM);
      *serial.mutable_serial_config() = settings;
      ABSL_RETURN_IF_ERROR(robot::comm::ValidateSerialCommConfig(serial));
    }
  }
  return absl::OkStatus();
}
}  // namespace
absl::StatusOr<BoardResources> ResolveBoardResources(const Board& board) {
  BoardResources result;
  ABSL_ASSIGN_OR_RETURN(auto wiring, ResolveMcuWiring(board));
  result.config = std::move(wiring.config);
  const bool host = board.board_type() == HOST_GPIO;
  if (host) {
    ABSL_ASSIGN_OR_RETURN(result.profile,
                          FindPinProfile(board.host_gpio_config().profile_id(),
                                         board.host_gpio_config().profile_version()));
    ABSL_ASSIGN_OR_RETURN(result.channels, ResolveHostStepDirChannels(board));
    for (const auto& channel : result.channels)
      if (!HostStepDirTimingSupported(channel.config, channel.timing))
        return absl::InvalidArgumentError("Unsupported host software STEP/DIR timing");
    ABSL_ASSIGN_OR_RETURN(result.pins, ResolveHostPins(board, result.channels));
  } else if (!board.peripherals().empty()) {
    if (!wiring.profile) return absl::InvalidArgumentError("MCU peripherals require pin_profile");
    result.profile = wiring.profile;
  }
  if (board.peripherals().empty()) return result;
  for (const auto& p : board.peripherals()) {
    ABSL_RETURN_IF_ERROR(ValidateSettings(*result.profile, p));
  }
  ABSL_ASSIGN_OR_RETURN(
      result.peripherals,
      ResolvePeripheralClaims(result.config, *result.profile, result.pins, wiring.outputs));
  if (!host) {
    ABSL_RETURN_IF_ERROR(ValidateNativePeripherals(*result.profile, result.peripherals));
  }
  return result;
}
}  // namespace robot::board
