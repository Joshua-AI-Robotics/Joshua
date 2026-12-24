#include "robot/board/pin/pin_resource.h"

#include <set>
#include <utility>

#include "absl/strings/str_cat.h"
#include "utils/status_macros.h"

namespace robot::board {
std::string PinResource::identity() const {
  if (info.firmware_pin) return absl::StrCat(profile_id, ":mcu:", *info.firmware_pin);
  return absl::StrCat(info.chip_label, ":", info.line_name);
}

absl::StatusOr<const PinInfo*> ResolvePinReference(const PinProfile& profile, const PinRef& ref) {
  if (ref.address_case() == PinRef::kHeaderPin)
    return profile.FindPin(ref.header_pin(), ref.connector());
  const PinInfo* found = nullptr;
  for (const auto& pin : profile.pins) {
    const auto& header = pin.connector.empty() ? profile.connector : pin.connector;
    if ((ref.address_case() == PinRef::kSignal && ref.signal() == header + "." + pin.signal) ||
        (ref.address_case() == PinRef::kFirmwarePin && pin.firmware_pin &&
         *pin.firmware_pin == ref.firmware_pin())) {
      if (found) return absl::InvalidArgumentError("Ambiguous pin reference");
      found = &pin;
    }
  }
  if (!found) return absl::InvalidArgumentError("Unknown pin reference");
  if (!ref.connector().empty() &&
      ref.connector() != (found->connector.empty() ? profile.connector : found->connector))
    return absl::InvalidArgumentError("Pin reference connector mismatch");
  return found;
}

absl::StatusOr<PinResource> ResolvePin(const PinProfile& profile, const DigitalPinConfig& config) {
  ABSL_ASSIGN_OR_RETURN(const auto* found, ResolvePinReference(profile, config.pin()));
  if (found->kind != PinKind::kGpio)
    return absl::InvalidArgumentError("Power, ground, reserved or peripheral-only pin is not GPIO");
  if (config.name().empty() || config.purpose().empty())
    return absl::InvalidArgumentError("Digital pin needs name and purpose");
  if (!DigitalBias_IsValid(config.bias()))
    return absl::InvalidArgumentError("Unknown digital bias");
  const bool input = config.direction() == DIGITAL_INPUT;
  const auto bias = config.bias();
  const auto policy = input ? found->input_bias.value_or(profile.bias) : profile.bias;
  switch (policy) {
    case BiasPolicy::kPreserve:
      if (bias != DIGITAL_BIAS_AS_IS)
        return absl::InvalidArgumentError(
            profile.id +
            " requires DIGITAL_BIAS_AS_IS. Configure pulls via pinmux or external resistors.");
      break;
    case BiasPolicy::kLinuxConfigurable:
      break;
    case BiasPolicy::kMcuInput:
    case BiasPolicy::kMcuExternalOnly:
      if (input && bias == DIGITAL_BIAS_AS_IS)
        return absl::InvalidArgumentError("MCU input requires an explicit bias");
      if (input && policy == BiasPolicy::kMcuExternalOnly && bias != DIGITAL_BIAS_DISABLED)
        return absl::InvalidArgumentError("This input has no internal pulls");
      if (!input && bias != DIGITAL_BIAS_AS_IS)
        return absl::InvalidArgumentError("MCU outputs cannot configure pulls");
      break;
  }
  if (config.direction() == DIGITAL_OUTPUT && found->Supports(PinFunction::kDigitalOutput)) {
    if (!config.has_initial_value() || !config.has_shutdown_value())
      return absl::InvalidArgumentError(
          "Digital output needs explicit initial_value and shutdown_value");
  } else if (config.direction() == DIGITAL_INPUT && found->Supports(PinFunction::kDigitalInput)) {
    if (config.has_initial_value() || config.has_shutdown_value())
      return absl::InvalidArgumentError("Digital input cannot declare output values");
  } else {
    return absl::InvalidArgumentError("Unsupported digital direction");
  }
  return PinResource{profile.id,
                     profile.version,
                     found->connector.empty() ? profile.connector : found->connector,
                     *found,
                     config};
}

absl::StatusOr<std::vector<PinResource>> ResolveHostGpioPins(const Board& config) {
  if (config.board_type() != HOST_GPIO || !config.has_host_gpio_config() || config.name().empty())
    return absl::InvalidArgumentError("HOST_GPIO requires a board name and host_gpio_config");
  if (config.has_comm() || config.has_firmware() || config.has_joshua_wire_host_policy() ||
      config.has_pin_profile() || config.protocol() != BOARD_PROTOCOL_UNSPECIFIED)
    return absl::InvalidArgumentError(
        "HOST_GPIO uses host_gpio_config without comm, firmware, protocol or pin_profile");
  const auto& c = config.host_gpio_config();
  ABSL_ASSIGN_OR_RETURN(const auto* profile, FindPinProfile(c.profile_id(), c.profile_version()));
  if (profile->backend != PinBackend::kLinux)
    return absl::InvalidArgumentError("HOST_GPIO requires a Linux pin source");
  if (c.pins().empty() && config.peripherals().empty() && config.channels().empty())
    return absl::InvalidArgumentError("HOST_GPIO has no configured pins/peripherals");
  std::set<std::string> names, claims;
  std::vector<PinResource> pins;
  for (const auto& pin : c.pins()) {
    auto resolved = ResolvePin(*profile, pin);
    if (!resolved.ok())
      return absl::InvalidArgumentError(absl::StrCat(
          "Board '", config.name(), "' pin '", pin.name(), "': ", resolved.status().message()));
    if (!names.insert(pin.name()).second || !claims.insert(resolved->identity()).second)
      return absl::InvalidArgumentError("Duplicate digital pin name or physical GPIO claim");
    pins.push_back(std::move(*resolved));
  }
  return pins;
}

}  // namespace robot::board
