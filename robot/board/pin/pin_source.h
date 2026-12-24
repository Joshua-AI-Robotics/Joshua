#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "absl/status/statusor.h"

namespace robot::board {

enum class PinBackend { kLinux, kMcu };

enum class PinKind { kGpio, kPower, kGround, kPeripheral, kReserved };

// Documented hardware functions, independent of the configured robot purpose
// and of which Joshua backends are installed. A pin can support several mux
// alternatives; drivers must request one and arrange the corresponding pinmux.
enum class PinFunction { kDigitalInput, kDigitalOutput, kPwm, kI2c, kSpi, kUart, kI2s, kClock };
const char* PinFunctionName(PinFunction function);

struct PwmPinInfo {
  // Stable platform controller identity, not a Linux pwmchip number. Pi uses
  // the device-tree node label; Jetson uses NVIDIA's controller device name.
  std::string controller;
  uint32_t channel;
};

enum class BiasPolicy { kPreserve, kLinuxConfigurable, kMcuInput, kMcuExternalOnly };

// A physical connector position, including supply and ground pins. This is the
// reusable hardware source for drivers; it requires no GPIO config or device I/O.
struct PinInfo {
  uint32_t header_pin;
  std::string signal;
  PinKind kind;
  uint32_t voltage_mv;  // Nominal domain; 0 means unknown/not applicable.
  std::vector<PinFunction> functions;
  std::string chip_label;
  std::string line_name;
  uint32_t documented_offset = 0;  // Informational; runtime resolves line_name.
  std::optional<PwmPinInfo> pwm;
  std::string alternatives;
  std::string restrictions;
  std::string connector;                 // Override for boards with several headers.
  std::optional<uint32_t> firmware_pin;  // Zero is valid; absent on non-GPIO positions.
  std::optional<BiasPolicy> input_bias;
  bool Supports(PinFunction function) const;
};

struct PeripheralPinRoute {
  PinFunction function;
  std::vector<uint32_t> pins;  // SPI clock/MOSI/MISO/CS; I2C SDA/SCL; UART TX/RX.
  std::optional<uint32_t> chip_select;
  std::string controller;
};

struct PinProfile {
  std::string id;
  uint32_t version;
  std::string model;
  std::string connector;
  std::vector<std::string> compatible;  // Exact device-tree compatible tokens.
  std::vector<PinInfo> pins;            // Every physical connector position.
  std::vector<std::string> sources;
  PinBackend backend = PinBackend::kLinux;
  BiasPolicy bias = BiasPolicy::kPreserve;
  // Stable BoardType name keeps this hardware catalog independent of protobuf.
  std::string board_type;
  unsigned firmware_board = 0;
  unsigned spi_count = 0;
  unsigned i2c_count = 0;
  unsigned uart_count = 0;
  std::vector<PeripheralPinRoute> peripheral_routes;

  // Supply/ground/reserved positions remain inspectable. RequirePin additionally
  // checks the requested function and rejects reserved positions for drivers.
  absl::StatusOr<const PinInfo*> FindPin(uint32_t header_pin,
                                         const std::string& connector = {}) const;
  absl::StatusOr<const PinInfo*> RequirePin(uint32_t header_pin,
                                            PinFunction function,
                                            const std::string& connector = {}) const;
};

const std::vector<PinProfile>& PinProfiles();
absl::StatusOr<const PinProfile*> FindPinProfile(const std::string& id, uint32_t version);

}  // namespace robot::board
