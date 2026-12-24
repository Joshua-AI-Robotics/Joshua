#pragma once

#include <cstdint>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "utils/robot_time.h"

namespace robot::board {

// Expose the process-global clock to host-side board and channel drivers.
using ::joshua::RobotTime;

enum class TargetMode { kPosition, kVelocity, kTorque };

struct ChannelFeedback {
  float position = 0.0f;  // Channel's native unit (steps, ticks).
  float velocity = 0.0f;
  uint32_t fault_flags = 0;
  bool velocity_valid = false;  // An absent velocity must not become a fabricated zero.
};

// One motor slot on one board. How the command reaches the controller
// (serial frame, UDP frame, EtherCAT PDO field, servo bus register write)
// is the board's problem. Values are in the board's native unit; the motor
// driver owns the degrees<->native conversion (robot/board/AGENTS.md).
class BoardChannel {
 public:
  virtual ~BoardChannel() = default;
  // Torque semantics (robot/board/AGENTS.md):
  // Enable/Disable is the on/off gate — use it for any board whose torque
  // is fundamentally a binary enable register (STS3215's torque-enable
  // byte). Reserve TargetMode::kTorque for boards with a genuine continuous
  // torque target; a channel with no such register returns
  // UnimplementedError from it rather than reinterpreting it as on/off.
  virtual absl::Status Enable() = 0;
  virtual absl::Status EnableAtPresentPosition(float minimum, float maximum, uint32_t move_speed) {
    return absl::UnimplementedError("Channel cannot enable at a verified position");
  }
  virtual absl::Status Disable() = 0;
  // A board that cannot do a mode returns UnimplementedError from it.
  // TODO(hmoon): Add a transport-independent structured command with optional
  // fields and explicit control semantics (velocity target vs position speed
  // limit). Expose supported combinations per channel and reject unsupported
  // fields before writes. Preserve a combined command through the board boundary
  // instead of splitting it into SetTarget calls that can overwrite each other.
  virtual absl::Status SetTarget(TargetMode mode, float value) = 0;
  virtual absl::StatusOr<ChannelFeedback> ReadFeedback() = 0;
};

}  // namespace robot::board
