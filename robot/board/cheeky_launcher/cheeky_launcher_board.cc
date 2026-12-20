#include "robot/board/cheeky_launcher/cheeky_launcher_board.h"

#include <cmath>
#include <cstdint>
#include <map>
#include <mutex>
#include <set>
#include <utility>

#include "absl/strings/str_cat.h"
#include "robot/comm/factory/comm_factory.h"
#include "robot/comm/interfaces/message_transport.h"
#include "utils/status_macros.h"

namespace robot::board {

struct CheekyLauncherSharedState {
  std::shared_ptr<robot::comm::MessageTransport> transport;
  uint32_t vendor_id = 0;
  uint32_t product_id = 0;
  std::mutex mutex;
  bool active = true;
  uint8_t pan_bits = 0;
  uint8_t tilt_bits = 0;
  uint8_t fire_bits = 0;

  absl::Status SendCombinedLocked() {
    if (!active || !transport) {
      return absl::FailedPreconditionError("Cheeky launcher board is not active.");
    }
    const uint8_t mask = static_cast<uint8_t>(pan_bits | tilt_bits | fire_bits);
    const auto report = BuildCheekyReport(vendor_id, product_id, mask);
    return transport->Send(report);
  }
};

namespace {

class CheekyLauncherChannel final : public BoardChannel {
 public:
  CheekyLauncherChannel(std::shared_ptr<CheekyLauncherSharedState> state, CheekyLauncherRole role)
      : state_(std::move(state)), role_(role) {}

  absl::Status Enable() override {
    std::lock_guard<std::mutex> lock(state_->mutex);
    if (!state_->active) {
      return absl::FailedPreconditionError("Cheeky launcher board is closed.");
    }
    enabled_ = true;
    return absl::OkStatus();
  }

  absl::Status Disable() override {
    std::lock_guard<std::mutex> lock(state_->mutex);
    enabled_ = false;
    ClearRoleBitsLocked();
    if (!state_->active) return absl::OkStatus();
    return state_->SendCombinedLocked();
  }

  absl::Status SetTarget(TargetMode mode, float value) override {
    if (!std::isfinite(value)) {
      return absl::InvalidArgumentError("Cheeky launcher target must be finite.");
    }
    if (mode != TargetMode::kVelocity) {
      return absl::UnimplementedError(
          "Cheeky launcher channels support TargetMode::kVelocity only.");
    }
    std::lock_guard<std::mutex> lock(state_->mutex);
    if (!state_->active) {
      return absl::FailedPreconditionError("Cheeky launcher board is closed.");
    }
    if (!enabled_) {
      return absl::FailedPreconditionError("Cheeky launcher channel is not enabled.");
    }
    switch (role_) {
      case CHEEKY_ROLE_PAN:
        state_->pan_bits = value < 0.0f ? kCheekyCmdLeft : (value > 0.0f ? kCheekyCmdRight : 0);
        break;
      case CHEEKY_ROLE_TILT:
        state_->tilt_bits = value < 0.0f ? kCheekyCmdDown : (value > 0.0f ? kCheekyCmdUp : 0);
        break;
      case CHEEKY_ROLE_FIRE:
        if (value < 0.0f) {
          return absl::InvalidArgumentError("Cheeky trigger target must be non-negative.");
        }
        state_->fire_bits = value > 0.0f ? kCheekyCmdFire : 0;
        break;
      default:
        return absl::InvalidArgumentError("Invalid Cheeky channel role.");
    }
    return state_->SendCombinedLocked();
  }

  absl::StatusOr<ChannelFeedback> ReadFeedback() override {
    return absl::UnimplementedError("Cheeky launcher has no position or velocity feedback.");
  }

  void ForceDisableLocked() {
    enabled_ = false;
  }

 private:
  void ClearRoleBitsLocked() {
    switch (role_) {
      case CHEEKY_ROLE_PAN:
        state_->pan_bits = 0;
        break;
      case CHEEKY_ROLE_TILT:
        state_->tilt_bits = 0;
        break;
      case CHEEKY_ROLE_FIRE:
        state_->fire_bits = 0;
        break;
      default:
        break;
    }
  }

  std::shared_ptr<CheekyLauncherSharedState> state_;
  const CheekyLauncherRole role_;
  bool enabled_ = false;
};

absl::Status ValidateCheekyChannel(const Channel& channel,
                                   std::set<CheekyLauncherRole>& seen_roles) {
  if (!channel.has_cheeky_channel()) {
    return absl::InvalidArgumentError(
        absl::StrCat("CHEEKY_LAUNCHER channel ", channel.index(), " requires cheeky_channel."));
  }
  const auto role = channel.cheeky_channel().role();
  switch (role) {
    case CHEEKY_ROLE_PAN:
    case CHEEKY_ROLE_TILT:
      if (channel.drive() != USB_HID_AXIS) {
        return absl::InvalidArgumentError(
            "CHEEKY_ROLE_PAN and CHEEKY_ROLE_TILT require USB_HID_AXIS drive.");
      }
      break;
    case CHEEKY_ROLE_FIRE:
      if (channel.drive() != USB_HID_TRIGGER) {
        return absl::InvalidArgumentError("CHEEKY_ROLE_FIRE requires USB_HID_TRIGGER drive.");
      }
      break;
    case CHEEKY_ROLE_INVALID:
    default:
      return absl::InvalidArgumentError("CHEEKY_LAUNCHER channel has invalid role.");
  }
  if (!seen_roles.insert(role).second) {
    return absl::InvalidArgumentError(
        absl::StrCat("CHEEKY_LAUNCHER declares duplicate role ", CheekyLauncherRole_Name(role)));
  }
  return absl::OkStatus();
}

}  // namespace

absl::Status CheekyLauncherBoard::Init(const robot::board::Board& config) {
  if (initialized_) {
    return absl::FailedPreconditionError(
        absl::StrCat("Cheeky launcher board '", config.name(), "' is already initialized."));
  }
  if (config.board_type() != CHEEKY_LAUNCHER) {
    return absl::InvalidArgumentError("CheekyLauncherBoard requires CHEEKY_LAUNCHER board_type.");
  }
  if (config.comm().comm_type() != robot::comm::USB_HID ||
      config.comm().transport_type() != robot::comm::MESSAGE) {
    return absl::InvalidArgumentError("CHEEKY_LAUNCHER requires USB_HID MESSAGE comm.");
  }
  if (config.channels().empty()) {
    return absl::InvalidArgumentError("CHEEKY_LAUNCHER requires at least one channel.");
  }

  std::set<uint32_t> indices;
  std::set<CheekyLauncherRole> seen_roles;
  for (const auto& channel : config.channels()) {
    if (!indices.insert(channel.index()).second) {
      return absl::InvalidArgumentError(absl::StrCat("Board '",
                                                     config.name(),
                                                     "' declares channel index ",
                                                     channel.index(),
                                                     " more than once."));
    }
    ABSL_RETURN_IF_ERROR(ValidateCheekyChannel(channel, seen_roles));
  }

  ABSL_ASSIGN_OR_RETURN(auto comm, robot::comm::CommFactory::CreateComm(config.comm()));
  ABSL_ASSIGN_OR_RETURN(auto transport,
                        robot::comm::GetCommTransport<robot::comm::MessageTransport>(comm));

  auto state = std::make_shared<CheekyLauncherSharedState>();
  state->transport = std::move(transport);
  state->vendor_id = config.comm().usb_hid_config().vendor_id();
  state->product_id = config.comm().usb_hid_config().product_id();
  ABSL_RETURN_IF_ERROR(state->SendCombinedLocked());

  channels_.clear();
  for (const auto& channel : config.channels()) {
    channels_[channel.index()] =
        std::make_shared<CheekyLauncherChannel>(state, channel.cheeky_channel().role());
  }
  state_ = std::move(state);
  config_ = config;
  initialized_ = true;
  return absl::OkStatus();
}

absl::StatusOr<std::shared_ptr<BoardChannel>> CheekyLauncherBoard::OpenChannel(uint32_t index) {
  if (!initialized_) {
    return absl::FailedPreconditionError("Cheeky launcher board is not initialized.");
  }
  const auto it = channels_.find(index);
  if (it == channels_.end()) {
    return absl::NotFoundError(
        absl::StrCat("Board '", config_.name(), "' has no channel ", index, "."));
  }
  return it->second;
}

absl::Status CheekyLauncherBoard::EmergencyStop() {
  if (!initialized_ || !state_) {
    return absl::FailedPreconditionError("Cheeky launcher board is not initialized.");
  }
  std::lock_guard<std::mutex> lock(state_->mutex);
  state_->pan_bits = 0;
  state_->tilt_bits = 0;
  state_->fire_bits = 0;
  for (auto& [index, channel] : channels_) {
    static_cast<CheekyLauncherChannel*>(channel.get())->ForceDisableLocked();
  }
  return state_->SendCombinedLocked();
}

absl::Status CheekyLauncherBoard::Teardown() {
  if (!initialized_ || !state_) return absl::OkStatus();
  absl::Status stop_status;
  {
    std::lock_guard<std::mutex> lock(state_->mutex);
    state_->pan_bits = 0;
    state_->tilt_bits = 0;
    state_->fire_bits = 0;
    for (auto& [index, channel] : channels_) {
      static_cast<CheekyLauncherChannel*>(channel.get())->ForceDisableLocked();
    }
    if (state_->active) {
      stop_status = state_->SendCombinedLocked();
      state_->active = false;
    }
  }
  channels_.clear();
  state_.reset();
  initialized_ = false;
  return stop_status;
}

}  // namespace robot::board
