#pragma once
#include "robot/board/peripheral/peripheral_backend.h"
namespace robot::board {
struct PeripheralControllerIdentity {
  std::string name;
  std::string device_key;
};
class PeripheralSystem {
 public:
  virtual ~PeripheralSystem() = default;
  virtual std::vector<std::string> PwmChips() = 0;
  virtual absl::StatusOr<std::string> Read(const std::string& path) = 0;
  virtual absl::Status Write(const std::string& path, const std::string& value) = 0;
  virtual bool Exists(const std::string& path) = 0;
  virtual absl::StatusOr<PeripheralControllerIdentity> Controller(const std::string& path,
                                                                  bool character_device) = 0;
};
std::shared_ptr<PeripheralBackend> MakeLinuxPeripheralBackend(
    std::shared_ptr<PeripheralSystem> system = {});
}  // namespace robot::board
