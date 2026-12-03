#pragma once

#include <map>
#include <set>
#include <string>

#include "absl/status/status.h"
#include "ai/inference/proto/motor_policy.pb.h"

namespace ai::inference {
inline absl::Status ValidateOperatorTargetLocation(
    const MotorPolicy::Question& question,
    const std::map<std::string, MotorPolicy::Evidence::Kind>& evidence,
    const std::set<std::string>& inputs,
    const std::set<std::string>& choices) {
  if (!question.has_tracking() || inputs != std::set<std::string>{"frame", "target"} ||
      evidence.at("frame") != MotorPolicy::Evidence::RGB8 ||
      evidence.at("target") != MotorPolicy::Evidence::TEXT)
    return absl::InvalidArgumentError(
        "Operator tracking requires RGB8 frame and TEXT target inputs");
  if (choices !=
      std::set<std::string>{
          "target_absent", "target_centered", "target_left", "target_right", "uncertain"})
    return absl::InvalidArgumentError(
        "Operator tracking requires the five target-location choices");
  for (const auto& choice : question.choices()) {
    if (choice.label() != "target_left" && choice.label() != "target_right" &&
        !choice.has_no_command())
      return absl::InvalidArgumentError("Only a directional tracking choice may produce motion");
  }
  return absl::OkStatus();
}
}  // namespace ai::inference
