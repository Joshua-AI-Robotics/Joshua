#pragma once

#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "absl/types/span.h"
#include "robot/comm/interfaces/message_transport.h"
#include "robot/comm/proto/comm.pb.h"

namespace robot::comm::usb_hid {

inline constexpr uint32_t kDefaultUsbHidTimeoutMs = 100;

class HidrawMessageTransport final : public robot::comm::MessageTransport {
 public:
  ~HidrawMessageTransport() override;

  HidrawMessageTransport(const HidrawMessageTransport&) = delete;
  HidrawMessageTransport& operator=(const HidrawMessageTransport&) = delete;

  static absl::StatusOr<std::shared_ptr<HidrawMessageTransport>> Open(
      const robot::comm::UsbHidConfig& config,
      const std::string& sysfs_class_dir = "/sys/class/hidraw");

  static absl::StatusOr<std::shared_ptr<HidrawMessageTransport>> CreateFromFdForTesting(
      int fd, uint32_t timeout_ms = kDefaultUsbHidTimeoutMs);

  static absl::StatusOr<std::string> ResolveHidrawDevicePath(
      uint32_t vendor_id,
      uint32_t product_id,
      const std::string& sysfs_class_dir = "/sys/class/hidraw");

  absl::Status Send(absl::Span<const uint8_t> request) override;
  absl::StatusOr<std::vector<uint8_t>> Exchange(absl::Span<const uint8_t> request) override;

  void Close();
  const std::string& device_path() const {
    return device_path_;
  }

 private:
  HidrawMessageTransport(int fd, uint32_t timeout_ms, std::string device_path);

  absl::Status SendLocked(absl::Span<const uint8_t> request);

  mutable std::mutex mutex_;
  int fd_ = -1;
  uint32_t timeout_ms_ = kDefaultUsbHidTimeoutMs;
  std::string device_path_;
};

}  // namespace robot::comm::usb_hid
