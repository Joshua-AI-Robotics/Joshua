#pragma once

#include <cstdint>

#include "absl/status/status.h"
#include "config/proto/config.pb.h"

namespace config {

// Config-wide entry point for integrity checks before launching nodes. Composes
// resource, node-assignment, serial-setting, and bus-ownership checks; additional
// config sections can add their checks here. Does not open hardware or create
// drivers. Sensor config checks and dependency extraction are private to this
// module; factories retain defensive checks at construction boundaries.
absl::Status ValidateConfig(const config::Config& config);

// The export tool validates just this section, without inspecting hardware.
absl::Status ValidateRos2Network(const Ros2NetworkConfig& config);

inline uint32_t ParticipantScanCount(const Ros2NetworkConfig& config) {
  return config.has_participant_scan_count() ? config.participant_scan_count() : 32;
}

}  // namespace config
