#include <utility>

#include "robot/board/pin/pin_resource.h"
#include "utils/status_macros.h"

namespace robot::board {

absl::StatusOr<McuWiring> ResolveMcuWiring(const Board& input) {
  McuWiring wiring;
  auto& config = wiring.config;
  config = input;
  if (config.board_type() == HOST_GPIO) return wiring;
  if (!config.has_pin_profile()) {
    for (const auto& channel : config.channels())
      if (channel.has_step_dir_wiring())
        return absl::InvalidArgumentError("Named MCU wiring requires pin_profile");
    return wiring;
  }
  ABSL_ASSIGN_OR_RETURN(const auto* profile,
                        FindPinProfile(config.pin_profile().id(), config.pin_profile().version()));
  if (profile->backend != PinBackend::kMcu ||
      profile->board_type != BoardType_Name(config.board_type()))
    return absl::InvalidArgumentError("MCU pin profile does not match board type");
  wiring.profile = profile;
  auto& claims = wiring.outputs;
  for (auto& channel : *config.mutable_channels()) {
    if (channel.drive() != STEP_DIR || !channel.has_step_dir())
      return absl::InvalidArgumentError("MCU profile wiring currently supports STEP_DIR");
    auto* setup = channel.mutable_step_dir();
    uint32_t ids[3];
    if (channel.has_step_dir_wiring()) {
      if (setup->has_step_pin() || setup->has_dir_pin() || setup->has_enable_pin())
        return absl::InvalidArgumentError("Do not mix named wiring and legacy MCU numeric pins");
      const auto& pins = channel.step_dir_wiring();
      const PinRef* refs[] = {&pins.step(), &pins.direction(), &pins.enable()};
      for (int i = 0; i < 3; ++i) {
        ABSL_ASSIGN_OR_RETURN(const auto* pin, ResolvePinReference(*profile, *refs[i]));
        if (pin->kind != PinKind::kGpio || !pin->Supports(PinFunction::kDigitalOutput) ||
            !pin->firmware_pin)
          return absl::InvalidArgumentError("STEP_DIR requires an available MCU output pin");
        ids[i] = *pin->firmware_pin;
      }
      channel.clear_step_dir_wiring();
    } else {
      if (!setup->has_step_pin() || !setup->has_dir_pin() || !setup->has_enable_pin())
        return absl::InvalidArgumentError(
            "Profiled STEP_DIR requires explicit step_pin, dir_pin and enable_pin");
      ids[0] = setup->step_pin();
      ids[1] = setup->dir_pin();
      ids[2] = setup->enable_pin();
      for (const auto id : ids) {
        PinRef ref;
        ref.set_firmware_pin(id);
        ABSL_ASSIGN_OR_RETURN(const auto* pin, ResolvePinReference(*profile, ref));
        if (pin->kind != PinKind::kGpio || !pin->Supports(PinFunction::kDigitalOutput))
          return absl::InvalidArgumentError("Configured MCU pin is unavailable for output");
      }
    }
    for (const auto id : ids)
      if (!claims.insert(id).second)
        return absl::InvalidArgumentError("Duplicate MCU pin claim across channels/signals");
    setup->set_step_pin(ids[0]);
    setup->set_dir_pin(ids[1]);
    setup->set_enable_pin(ids[2]);
  }
  return wiring;
}

absl::StatusOr<Board> ResolveMcuBoardPins(const Board& input) {
  ABSL_ASSIGN_OR_RETURN(auto wiring, ResolveMcuWiring(input));
  return std::move(wiring.config);
}

}  // namespace robot::board
