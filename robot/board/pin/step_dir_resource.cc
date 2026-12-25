#include "robot/board/pin/step_dir_resource.h"

#include <set>

#include "utils/status_macros.h"
namespace robot::board {
absl::StatusOr<std::vector<PinResource>> ResolveHostPins(
    const Board& board, const std::vector<HostStepDirResource>& channels) {
  ABSL_ASSIGN_OR_RETURN(auto pins, ResolveHostGpioPins(board));
  std::set<std::string> names, claims;
  for (const auto& pin : pins) {
    names.insert(pin.config.name());
    claims.insert(pin.identity());
  }
  for (const auto& channel : channels) {
    for (const auto* pin : {&channel.enable, &channel.step, &channel.direction}) {
      if (!names.insert(pin->config.name()).second || !claims.insert(pin->identity()).second)
        return absl::InvalidArgumentError("STEP/DIR conflicts with another host GPIO claim");
      pins.push_back(*pin);
    }
  }
  return pins;
}
bool HostStepDirTimingSupported(const StepDirConfig& config,
                                const HostSoftwareStepDirConfig& timing) {
  const auto rate = config.max_pulse_rate_hz();
  const uint64_t width = config.step_pulse_width_us();
  return rate > 0 && rate <= kHostStepDirMaximumPulseRateHz &&
         width >= kHostStepDirMinimumPulseWidthUs && width * 2 <= 1000000 / rate &&
         timing.direction_setup_us() >= 20 && timing.direction_setup_us() <= 1000000 &&
         timing.maximum_lateness_us() >= 1000 && timing.maximum_lateness_us() <= 1000000;
}

absl::StatusOr<std::vector<HostStepDirResource>> ResolveHostStepDirChannels(const Board& config) {
  std::vector<HostStepDirResource> result;
  const auto& host = config.host_gpio_config();
  if (host.has_software_step_dir() != !config.channels().empty())
    return absl::InvalidArgumentError(
        "Host motor channels require explicit software_step_dir timing");
  if (config.channels().empty()) return result;
  ABSL_ASSIGN_OR_RETURN(const auto* profile,
                        FindPinProfile(host.profile_id(), host.profile_version()));
  if (config.board_type() != HOST_GPIO || profile->backend != PinBackend::kLinux)
    return absl::InvalidArgumentError("Host STEP/DIR requires a Linux host pin profile");
  std::set<uint32_t> indices;
  std::set<std::string> claims;
  for (const auto& channel : config.channels()) {
    const auto& setup = channel.step_dir();
    if (!indices.insert(channel.index()).second || channel.drive() != STEP_DIR ||
        !channel.has_step_dir() || !channel.has_step_dir_wiring() || setup.has_step_pin() ||
        setup.has_dir_pin() || setup.has_enable_pin())
      return absl::InvalidArgumentError(
          "Host STEP/DIR needs unique channel indices and named wiring");
    const auto& wiring = channel.step_dir_wiring();
    const PinRef* refs[] = {&wiring.enable(), &wiring.step(), &wiring.direction()};
    const char* roles[] = {"enable", "step", "direction"};
    std::vector<PinResource> pins;
    for (int i = 0; i < 3; ++i) {
      DigitalPinConfig pin;
      pin.set_name("$stepdir." + std::to_string(channel.index()) + "." + roles[i]);
      pin.set_purpose(config.name() + " STEP/DIR channel " + std::to_string(channel.index()) + " " +
                      roles[i]);
      *pin.mutable_pin() = *refs[i];
      pin.set_direction(DIGITAL_OUTPUT);
      pin.set_active_low(i == 0 ? setup.enable_active_low() : i == 2 && setup.invert_dir());
      pin.set_initial_value(false);
      pin.set_shutdown_value(false);
      ABSL_ASSIGN_OR_RETURN(auto resolved, ResolvePin(*profile, pin));
      if (!claims.insert(resolved.identity()).second)
        return absl::InvalidArgumentError("Host STEP/DIR channels cannot share pins");
      pins.push_back(std::move(resolved));
    }
    result.push_back({channel.index(), setup, host.software_step_dir(), pins[0], pins[1], pins[2]});
  }
  return result;
}
}  // namespace robot::board
