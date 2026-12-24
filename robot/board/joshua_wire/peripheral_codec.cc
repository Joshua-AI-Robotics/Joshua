#include "robot/board/joshua_wire/peripheral_codec.h"

#include <cmath>
#include <map>

#include "utils/status_macros.h"
namespace robot::board {
absl::StatusOr<jw_peripheral_config_t> PeripheralConfig(const PeripheralResource& r) {
  jw_peripheral_config_t c{};
  for (const auto& pin : r.pins)
    if (!pin.firmware_pin || *pin.firmware_pin > 254)
      return absl::InvalidArgumentError("Peripheral has no native MCU pin");
  for (unsigned i = 0; i < 4; ++i)
    c.pins[i] = i < r.pins.size() ? static_cast<uint8_t>(*r.pins[i].firmware_pin) : 255;
  const auto& p = r.config;
  if (p.has_pwm()) {
    c.kind = JW_PERIPHERAL_PWM;
    c.value0 = p.pwm().frequency_hz();
    c.value1 = std::lround(p.pwm().initial_duty_cycle() * 65535);
  } else if (p.has_spi()) {
    c.kind = JW_PERIPHERAL_SPI;
    c.bus = p.spi().bus_index();
    c.value0 = p.spi().settings().speed_hz();
    c.value1 = p.spi().settings().mode();
  } else if (p.has_i2c()) {
    c.kind = JW_PERIPHERAL_I2C;
    c.bus = p.i2c().bus_index();
    c.value0 = p.i2c().settings().frequency_hz();
    c.value1 = p.i2c().settings().address();
    c.timeout_ms = p.i2c().settings().timeout_ms();
  } else if (p.has_uart()) {
    c.kind = JW_PERIPHERAL_UART;
    c.bus = p.uart().bus_index();
    c.value0 = p.uart().settings().baudrate();
  } else if (p.has_digital()) {
    c.kind = JW_PERIPHERAL_DIGITAL;
    const auto& d = p.digital();
    c.flags = (d.direction() == DIGITAL_OUTPUT ? 1 : 0) | (d.active_low() ? 2 : 0) |
              (d.initial_value() ? 4 : 0) | (d.shutdown_value() ? 8 : 0) |
              (static_cast<unsigned>(d.bias()) << 4);
  } else
    return absl::InvalidArgumentError("Unsupported MCU peripheral");
  uint8_t bytes[JW_PERIPHERAL_CONFIG_LEN];
  if (jw_encode_peripheral_config(bytes, sizeof(bytes), &c) < 0)
    return absl::InvalidArgumentError("Invalid MCU peripheral settings");
  return c;
}

absl::Status ValidateNativePeripherals(const PinProfile& profile,
                                       const std::vector<PeripheralResource>& resources) {
  std::map<std::string, std::string> claims;
  auto claim = [&](const PeripheralClaim& c) -> absl::Status {
    auto [it, inserted] = claims.emplace(c.identity, c.sharing);
    if (!inserted && (c.sharing.empty() || it->second != c.sharing))
      return absl::InvalidArgumentError("Conflicting MCU resource: " + c.identity);
    return absl::OkStatus();
  };
  for (const auto& resource : resources) {
    const auto& c = resource.config;
    if (c.has_pwm())
      ABSL_RETURN_IF_ERROR(claim({"mcu:pwm-timers", std::to_string(c.pwm().frequency_hz())}));
    if (c.has_uart())
      ABSL_RETURN_IF_ERROR(claim({"mcu:uart:" + std::to_string(c.uart().bus_index()), {}}));
    {
      ABSL_ASSIGN_OR_RETURN(auto native, PeripheralConfig(resource));
      if (native.kind == JW_PERIPHERAL_SPI || native.kind == JW_PERIPHERAL_I2C) {
        std::string settings;
        const unsigned count = native.kind == JW_PERIPHERAL_SPI ? 3 : 2;
        for (unsigned i = 0; i < count; ++i) settings += std::to_string(native.pins[i]) + ":";
        if (native.kind == JW_PERIPHERAL_I2C)
          settings += std::to_string(native.value0) + ":" + std::to_string(native.timeout_ms);
        ABSL_RETURN_IF_ERROR(
            claim({"mcu:bus:" + std::to_string(native.kind) + ":" + std::to_string(native.bus),
                   settings}));
      }
      if (!jw_peripheral_route_valid(profile.firmware_board, &native))
        return absl::InvalidArgumentError(
            "Unsupported native MCU route, bias or I2C timeout policy");
    }
  }
  return absl::OkStatus();
}
}  // namespace robot::board
