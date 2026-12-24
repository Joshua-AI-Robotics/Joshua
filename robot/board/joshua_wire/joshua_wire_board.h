#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <string>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "firmware/common/joshua_wire_commands.h"
#include "firmware/common/joshua_wire_profiles.h"
#include "robot/board/interfaces/board_interface.h"
#include "robot/board/peripheral/peripheral_group.h"
#include "robot/board/proto/board.pb.h"
#include "utils/joshua_runtime.h"

namespace robot::board {

class JoshuaWireCommandClient;

// Shared JoshuaWire engine: protocol reset, IDENTIFY, channel configuration and
// command dispatch. CommFactory supplies message-only or paired message/cyclic
// capabilities. JW shares one session across both planes. Link lifecycle and timing belong to comm.
// Only STEP_DIR channel configuration is implemented.
class JoshuaWireBoard : public BoardInterface {
 public:
  explicit JoshuaWireBoard(robot::board::BoardType expected_board_type)
      : expected_board_type_(expected_board_type) {}
  ~JoshuaWireBoard() override {
    joshua::RunCleanup("JoshuaWire board teardown", [&] { joshua::ThrowIfError(Teardown()); });
  }

  absl::Status Init(const robot::board::Board& config) final;
  absl::StatusOr<std::shared_ptr<BoardChannel>> OpenChannel(uint32_t index) final;
  absl::StatusOr<std::shared_ptr<ScalarSensor>> SubscribeScalar(uint32_t function,
                                                                uint32_t period_us) final;
  absl::StatusOr<std::shared_ptr<PwmOutput>> OpenPwm(const std::string&) final;
  absl::StatusOr<std::shared_ptr<robot::comm::SpiTransport>> OpenSpi(const std::string&) final;
  absl::StatusOr<std::shared_ptr<robot::comm::I2cTransport>> OpenI2c(const std::string&) final;
  absl::StatusOr<std::shared_ptr<robot::comm::ByteStream>> OpenUart(const std::string&) final;
  absl::StatusOr<std::shared_ptr<DigitalPin>> OpenDigitalPin(const std::string&) final;
  absl::Status Teardown() final;
  absl::Status EmergencyStop() final;

 private:
  absl::Status InitResolved(const Board&, const BoardResources&) final;
  absl::Status ValidateConfig(const robot::board::Board& config) const;
  absl::Status IdentifyAndValidate(JoshuaWireCommandClient& commands,
                                   const robot::board::Board& config);

  const robot::board::BoardType expected_board_type_;
  std::map<uint8_t, jw_function_descriptor_t> functions_;
  uint32_t boot_id_ = 0;
  std::map<uint8_t, jw_actuator_schema_t> schemas_;

  std::shared_ptr<PeripheralGroup> peripherals_;
  std::map<std::string, std::shared_ptr<DigitalPin>> digital_;
  bool initialized_ = false;
  std::string name_;
  std::shared_ptr<JoshuaWireCommandClient> commands_;
  std::map<uint32_t, std::shared_ptr<BoardChannel>> channels_;
};

}  // namespace robot::board
