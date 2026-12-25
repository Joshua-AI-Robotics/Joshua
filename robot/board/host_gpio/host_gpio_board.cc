#include "robot/board/host_gpio/host_gpio_board.h"

#include <set>
#include <utility>

#include "absl/strings/str_cat.h"
#include "robot/board/host_gpio/linux_gpio_backend.h"
#include "robot/board/host_gpio/peripheral_backend.h"
#include "robot/board/peripheral/board_resources.h"
#include "utils/status_macros.h"

namespace robot::board {

namespace {
absl::Status CombineErrors(const absl::Status& first, const absl::Status& next) {
  if (first.ok()) return next;
  if (next.ok()) return first;
  return absl::Status(first.code(), absl::StrCat(first.message(), "; ", next.message()));
}
}  // namespace

class HostGpioBoard::Pin final : public DigitalPin {
 public:
  Pin(PinResource resource, std::unique_ptr<GpioLine> line)
      : resource_(std::move(resource)), line_(std::move(line)) {}
  const PinResource& resource() const override {
    return resource_;
  }
  absl::StatusOr<bool> Read() override {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!line_) return absl::FailedPreconditionError("GPIO pin is closed");
    auto value = line_->Read();
    if (!value.ok()) return Release(Context("read", value.status()));
    return *value;
  }
  absl::Status Write(bool active) override {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!line_) return absl::FailedPreconditionError("GPIO pin is closed");
    if (resource_.config.direction() != DIGITAL_OUTPUT)
      return absl::FailedPreconditionError("Cannot write to digital input");
    auto status = line_->Write(active);
    if (!status.ok()) return Release(Context("write", status));
    return status;
  }
  absl::Status Close() {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!line_) return fault_;
    return Release(absl::OkStatus());
  }

 private:
  absl::Status Context(const char* operation, const absl::Status& status) const {
    if (status.ok()) return status;
    return absl::Status(status.code(),
                        absl::StrCat("GPIO '",
                                     resource_.config.name(),
                                     "' (",
                                     resource_.config.purpose(),
                                     ", ",
                                     resource_.identity(),
                                     ") ",
                                     operation,
                                     ": ",
                                     status.message()));
  }
  absl::Status Release(const absl::Status& status) {
    fault_ = status;
    if (resource_.config.direction() == DIGITAL_OUTPUT)
      fault_ = CombineErrors(
          fault_, Context("shutdown write", line_->Write(resource_.config.shutdown_value())));
    line_.reset();
    return fault_;
  }
  const PinResource resource_;
  std::mutex mutex_;
  std::unique_ptr<GpioLine> line_;
  absl::Status fault_;
};

HostGpioBoard::HostGpioBoard() : HostGpioBoard(std::make_shared<LinuxGpioBackend>()) {
  reserve_resources_ = true;
}
HostGpioBoard::HostGpioBoard(std::shared_ptr<GpioBackend> backend,
                             std::shared_ptr<PeripheralBackend> peripherals)
    : backend_(std::move(backend)),
      peripheral_backend_(peripherals ? std::move(peripherals) : MakeLinuxPeripheralBackend()) {}
HostGpioBoard::~HostGpioBoard() {
  Teardown().IgnoreError();
}

absl::Status HostGpioBoard::Init(const Board& config) {
  ABSL_ASSIGN_OR_RETURN(const auto plan, ResolveBoardResources(config));
  return InitResolved(plan.config, plan);
}
absl::Status HostGpioBoard::InitResolved(const Board& config, const BoardResources& plan) {
  std::lock_guard<std::mutex> lock(mutex_);
  if (used_) return absl::FailedPreconditionError("GPIO board lifecycle already started");
  if (config.board_type() != HOST_GPIO || !plan.profile)
    return absl::InvalidArgumentError("Expected a resolved HOST_GPIO board");
  const auto* profile = plan.profile;
  const auto& resources = plan.pins;
  if (!backend_) return absl::InvalidArgumentError("GPIO backend is null");
  ABSL_RETURN_IF_ERROR(backend_->CheckPlatform(*profile));
  if (reserve_resources_) {
    std::vector<std::string> claims;
    for (const auto& p : resources) claims.push_back(PinIdentity(*profile, p.info));
    const auto& peripherals = plan.peripherals;
    for (const auto& p : peripherals)
      for (const auto& claim : p.claims) claims.push_back(claim.identity);
    const auto& configured = config.host_gpio_config().lease_directory();
    ABSL_ASSIGN_OR_RETURN(
        reservations_,
        ResourceLeases::Acquire(std::move(claims),
                                configured.empty() ? "/run/lock/joshua" : configured));
  }
  used_ = true;
  std::set<std::string> public_names;
  for (const auto& pin : config.host_gpio_config().pins()) public_names.insert(pin.name());
  std::map<std::string, std::shared_ptr<DigitalPin>> acquired;
  for (auto& resource : resources) {
    auto request = backend_->Request(resource);
    if (!request.ok()) {
      const auto rollback = ClosePins();
      return absl::Status(
          request.status().code(),
          absl::StrCat("Board '",
                       config.name(),
                       "' pin '",
                       resource.config.name(),
                       "' (",
                       resource.config.purpose(),
                       "): ",
                       request.status().message(),
                       rollback.ok() ? "" : absl::StrCat("; rollback: ", rollback.message())));
    }
    auto pin = std::make_shared<Pin>(resource, std::move(*request));
    acquired.emplace(pin->resource().identity(), pin);
    if (public_names.count(pin->resource().config.name()))
      pins_.emplace(pin->resource().config.name(), pin);
    acquisition_order_.push_back(std::move(pin));
  }
  auto started = scheduler_.Start(plan.channels, acquired);
  if (!started.ok()) return CombineErrors(started, ClosePins());
  auto group = PeripheralGroup::Open(plan.peripherals, peripheral_backend_);
  if (!group.ok()) {
    const auto cleanup = ClosePins();
    return absl::Status(
        group.status().code(),
        std::string(group.status().message()) +
            (cleanup.ok() ? "" : "; GPIO rollback: " + std::string(cleanup.message())));
  }
  peripherals_ = std::move(*group);
  initialized_ = true;
  return absl::OkStatus();
}

absl::StatusOr<std::shared_ptr<BoardChannel>> HostGpioBoard::OpenChannel(uint32_t index) {
  std::lock_guard<std::mutex> lock(mutex_);
  if (!initialized_) return absl::FailedPreconditionError("GPIO board is not initialized");
  return scheduler_.Open(index);
}

absl::StatusOr<std::shared_ptr<DigitalPin>> HostGpioBoard::OpenDigitalPin(const std::string& name) {
  std::lock_guard<std::mutex> lock(mutex_);
  if (!initialized_) return absl::FailedPreconditionError("GPIO board is not initialized");
  const auto it = pins_.find(name);
  if (it == pins_.end()) return absl::NotFoundError("Undeclared digital pin: " + name);
  return std::static_pointer_cast<DigitalPin>(it->second);
}

absl::Status HostGpioBoard::ClosePins() {
  auto result = scheduler_.Close();
  for (auto it = acquisition_order_.rbegin(); it != acquisition_order_.rend(); ++it)
    result = CombineErrors(result, (*it)->Close());
  if (peripherals_) result = CombineErrors(result, peripherals_->Close());
  initialized_ = false;
  reservations_.reset();
  // Keep closed pins and their faults until destruction; repeated cleanup reports
  // the original failure instead of converting an uncertain shutdown to success.
  return result;
}

absl::StatusOr<std::shared_ptr<PwmOutput>> HostGpioBoard::OpenPwm(const std::string& name) {
  std::lock_guard lock(mutex_);
  if (!initialized_) return absl::FailedPreconditionError("Board is closed");
  return peripherals_->Get<PwmOutput>(name);
}
absl::StatusOr<std::shared_ptr<robot::comm::SpiTransport>> HostGpioBoard::OpenSpi(
    const std::string& name) {
  std::lock_guard lock(mutex_);
  if (!initialized_) return absl::FailedPreconditionError("Board is closed");
  return peripherals_->Get<robot::comm::SpiTransport>(name);
}
absl::StatusOr<std::shared_ptr<robot::comm::I2cTransport>> HostGpioBoard::OpenI2c(
    const std::string& name) {
  std::lock_guard lock(mutex_);
  if (!initialized_) return absl::FailedPreconditionError("Board is closed");
  return peripherals_->Get<robot::comm::I2cTransport>(name);
}
absl::StatusOr<std::shared_ptr<robot::comm::ByteStream>> HostGpioBoard::OpenUart(
    const std::string& name) {
  std::lock_guard lock(mutex_);
  if (!initialized_) return absl::FailedPreconditionError("Board is closed");
  return peripherals_->Get<robot::comm::ByteStream>(name);
}
absl::Status HostGpioBoard::Teardown() {
  std::lock_guard<std::mutex> lock(mutex_);
  return ClosePins();
}

absl::Status HostGpioBoard::EmergencyStop() {
  return Teardown();
}
}  // namespace robot::board
