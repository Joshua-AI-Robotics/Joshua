#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <vector>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "robot/board/interfaces/board_interface.h"
#include "robot/board/proto/board.pb.h"

namespace robot::board {

struct CheekyLauncherSharedState;

inline constexpr uint32_t kCheekyDreamLinkVendorId = 0x0a81;
inline constexpr uint32_t kCheekyDreamLinkProductId = 0x0701;
inline constexpr uint32_t kCheekyThunderVendorId = 0x2123;
inline constexpr uint32_t kCheekyThunderProductId = 0x1010;

inline constexpr uint8_t kCheekyReportCommandPrefix = 0x02;
inline constexpr uint8_t kCheekyCmdDown = 0x01;
inline constexpr uint8_t kCheekyCmdUp = 0x02;
inline constexpr uint8_t kCheekyCmdLeft = 0x04;
inline constexpr uint8_t kCheekyCmdRight = 0x08;
inline constexpr uint8_t kCheekyCmdFire = 0x10;
inline constexpr uint8_t kCheekyCmdStop = 0x20;

// Formats an unnumbered Linux hidraw write buffer (leading 0x00 report ID)
// for Dream Link v1.0 (0x0a81:0x0701, 1-byte report) or Thunder (8-byte report).
inline std::vector<uint8_t> BuildCheekyReport(uint32_t vendor_id,
                                              uint32_t product_id,
                                              uint8_t command_mask) {
  if (vendor_id == kCheekyDreamLinkVendorId && product_id == kCheekyDreamLinkProductId) {
    return {0x00, command_mask};
  }
  const uint8_t payload = command_mask == 0 ? kCheekyCmdStop : command_mask;
  return {0x00, kCheekyReportCommandPrefix, payload, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
}

class CheekyLauncherBoard final : public BoardInterface {
 public:
  CheekyLauncherBoard() = default;

  absl::Status Init(const robot::board::Board& config) override;
  absl::StatusOr<std::shared_ptr<BoardChannel>> OpenChannel(uint32_t index) override;
  absl::Status Teardown() override;
  absl::Status EmergencyStop() override;

 private:
  bool initialized_ = false;
  robot::board::Board config_;
  std::shared_ptr<CheekyLauncherSharedState> state_;
  std::map<uint32_t, std::shared_ptr<BoardChannel>> channels_;
};

}  // namespace robot::board
