#include "robot/comm/usb_hid/hidraw_transport.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <climits>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#include "absl/strings/str_cat.h"
#include "utils/joshua_runtime.h"

namespace robot::comm::usb_hid {
namespace {

namespace fs = std::filesystem;
using SteadyClock = std::chrono::steady_clock;

constexpr size_t kMaxHidReportBytes = 4096;
constexpr size_t kExchangeReadBytes = 64;

bool ParseHidIdLine(const std::string& line, uint32_t* vendor_id, uint32_t* product_id) {
  constexpr const char kPrefix[] = "HID_ID=";
  if (line.rfind(kPrefix, 0) != 0) return false;
  const std::string value = line.substr(sizeof(kPrefix) - 1);
  const size_t first = value.find(':');
  if (first == std::string::npos) return false;
  const size_t second = value.find(':', first + 1);
  if (second == std::string::npos || second + 1 >= value.size()) return false;
  try {
    const std::string vid_str = value.substr(first + 1, second - first - 1);
    const std::string pid_str = value.substr(second + 1);
    size_t vid_pos = 0;
    size_t pid_pos = 0;
    const unsigned long vid = std::stoul(vid_str, &vid_pos, 16);
    const unsigned long pid = std::stoul(pid_str, &pid_pos, 16);
    if (vid_pos != vid_str.size() || pid_pos != pid_str.size() || vid > 0xFFFF || pid > 0xFFFF)
      return false;
    *vendor_id = static_cast<uint32_t>(vid);
    *product_id = static_cast<uint32_t>(pid);
    return true;
  } catch (...) {
    return false;
  }
}

int RemainingMs(SteadyClock::time_point deadline) {
  const auto remaining =
      std::chrono::duration_cast<std::chrono::milliseconds>(deadline - SteadyClock::now()).count();
  if (remaining <= 0) return 0;
  return static_cast<int>(std::min<int64_t>(remaining, INT_MAX));
}

}  // namespace

HidrawMessageTransport::HidrawMessageTransport(int fd, uint32_t timeout_ms, std::string device_path)
    : fd_(fd), timeout_ms_(timeout_ms), device_path_(std::move(device_path)) {}

HidrawMessageTransport::~HidrawMessageTransport() {
  Close();
}

void HidrawMessageTransport::Close() {
  std::lock_guard<std::mutex> lock(mutex_);
  if (fd_ >= 0) {
    ::close(fd_);
    fd_ = -1;
  }
}

absl::StatusOr<std::string> HidrawMessageTransport::ResolveHidrawDevicePath(
    uint32_t vendor_id, uint32_t product_id, const std::string& sysfs_class_dir) {
  if (vendor_id == 0 || vendor_id > 0xFFFF || product_id == 0 || product_id > 0xFFFF) {
    return absl::InvalidArgumentError("USB HID vendor_id and product_id must be 1..65535");
  }
  std::error_code ec;
  if (!fs::exists(sysfs_class_dir, ec)) {
    return absl::NotFoundError(
        absl::StrCat("HID sysfs directory does not exist: ", sysfs_class_dir));
  }
  std::vector<std::string> matches;
  for (const auto& entry : fs::directory_iterator(sysfs_class_dir, ec)) {
    const std::string name = entry.path().filename().string();
    if (name.rfind("hidraw", 0) != 0) continue;
    const fs::path uevent = entry.path() / "device/uevent";
    std::ifstream input(uevent);
    if (!input) continue;
    std::string line;
    while (std::getline(input, line)) {
      uint32_t vid = 0;
      uint32_t pid = 0;
      if (ParseHidIdLine(line, &vid, &pid) && vid == vendor_id && pid == product_id) {
        matches.push_back("/dev/" + name);
        break;
      }
    }
  }
  if (ec) {
    return absl::InternalError(
        absl::StrCat("Failed to scan ", sysfs_class_dir, ": ", ec.message()));
  }
  if (matches.empty()) {
    return absl::NotFoundError(absl::StrCat("No /dev/hidraw* device found for USB VID=0x",
                                            absl::Hex(vendor_id, absl::kZeroPad4),
                                            " PID=0x",
                                            absl::Hex(product_id, absl::kZeroPad4)));
  }
  std::sort(matches.begin(), matches.end());
  return matches.front();
}

absl::StatusOr<std::shared_ptr<HidrawMessageTransport>> HidrawMessageTransport::Open(
    const robot::comm::UsbHidConfig& config, const std::string& sysfs_class_dir) {
  if (config.vendor_id() == 0 || config.vendor_id() > 0xFFFF || config.product_id() == 0 ||
      config.product_id() > 0xFFFF) {
    return absl::InvalidArgumentError("USB HID requires vendor_id and product_id in 1..65535");
  }
  const uint32_t timeout_ms =
      config.has_timeout_ms() ? config.timeout_ms() : kDefaultUsbHidTimeoutMs;
  if (timeout_ms == 0 || timeout_ms > INT_MAX) {
    return absl::InvalidArgumentError("USB HID timeout_ms must be 1..INT_MAX");
  }

  std::string path = config.device_path();
  if (path.empty()) {
    auto resolved =
        ResolveHidrawDevicePath(config.vendor_id(), config.product_id(), sysfs_class_dir);
    if (!resolved.ok()) return resolved.status();
    path = *resolved;
  }

  const int fd = ::open(path.c_str(), O_RDWR | O_NONBLOCK | O_CLOEXEC);
  if (fd < 0) {
    return absl::UnavailableError(
        absl::StrCat("Failed to open USB HID device '", path, "': ", std::strerror(errno)));
  }
  return std::shared_ptr<HidrawMessageTransport>(
      new HidrawMessageTransport(fd, timeout_ms, std::move(path)));
}

absl::StatusOr<std::shared_ptr<HidrawMessageTransport>>
HidrawMessageTransport::CreateFromFdForTesting(int fd, uint32_t timeout_ms) {
  if (fd < 0) return absl::InvalidArgumentError("Invalid file descriptor");
  if (timeout_ms == 0 || timeout_ms > INT_MAX)
    return absl::InvalidArgumentError("USB HID timeout_ms must be 1..INT_MAX");
  return std::shared_ptr<HidrawMessageTransport>(
      new HidrawMessageTransport(fd, timeout_ms, "fd://" + std::to_string(fd)));
}

absl::Status HidrawMessageTransport::SendLocked(absl::Span<const uint8_t> request) {
  if (request.empty() || request.size() > kMaxHidReportBytes) {
    return absl::InvalidArgumentError("USB HID report size must be 1..4096 bytes");
  }
  if (fd_ < 0) return absl::FailedPreconditionError("USB HID transport is closed");
  if (joshua::CancellationRequested()) {
    return absl::CancelledError("USB HID shutdown requested; report not sent");
  }

  const auto deadline = SteadyClock::now() + std::chrono::milliseconds(timeout_ms_);
  size_t offset = 0;
  while (offset < request.size()) {
    if (joshua::CancellationRequested()) {
      return absl::CancelledError("USB HID shutdown requested during write");
    }
    const int wait_ms = RemainingMs(deadline);
    if (wait_ms == 0 && SteadyClock::now() >= deadline) {
      return absl::DeadlineExceededError("USB HID write timed out");
    }
    struct pollfd pfd {};
    pfd.fd = fd_;
    pfd.events = POLLOUT;
    const int polled = ::poll(&pfd, 1, wait_ms);
    if (polled < 0) {
      if (errno == EINTR) continue;
      return absl::UnavailableError(absl::StrCat("USB HID poll failed: ", std::strerror(errno)));
    }
    if (polled == 0) {
      return absl::DeadlineExceededError("USB HID write timed out");
    }
    if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
      return absl::UnavailableError("USB HID device disconnected or errored");
    }
    const ssize_t written = ::write(fd_, request.data() + offset, request.size() - offset);
    if (written < 0) {
      if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
      return absl::UnavailableError(absl::StrCat("USB HID write failed: ", std::strerror(errno)));
    }
    offset += static_cast<size_t>(written);
  }
  return absl::OkStatus();
}

absl::Status HidrawMessageTransport::Send(absl::Span<const uint8_t> request) {
  std::lock_guard<std::mutex> lock(mutex_);
  return SendLocked(request);
}

absl::StatusOr<std::vector<uint8_t>> HidrawMessageTransport::Exchange(
    absl::Span<const uint8_t> request) {
  std::lock_guard<std::mutex> lock(mutex_);
  auto sent = SendLocked(request);
  if (!sent.ok()) return sent;

  const auto deadline = SteadyClock::now() + std::chrono::milliseconds(timeout_ms_);
  while (true) {
    if (joshua::CancellationRequested()) {
      return absl::CancelledError("USB HID shutdown requested during read");
    }
    const int wait_ms = RemainingMs(deadline);
    if (wait_ms == 0 && SteadyClock::now() >= deadline) {
      return absl::DeadlineExceededError("USB HID read timed out");
    }
    struct pollfd pfd {};
    pfd.fd = fd_;
    pfd.events = POLLIN;
    const int polled = ::poll(&pfd, 1, wait_ms);
    if (polled < 0) {
      if (errno == EINTR) continue;
      return absl::UnavailableError(
          absl::StrCat("USB HID read poll failed: ", std::strerror(errno)));
    }
    if (polled == 0) {
      return absl::DeadlineExceededError("USB HID read timed out");
    }
    if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
      return absl::UnavailableError("USB HID device disconnected during read");
    }
    std::vector<uint8_t> response(kExchangeReadBytes);
    const ssize_t read_bytes = ::read(fd_, response.data(), response.size());
    if (read_bytes < 0) {
      if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
      return absl::UnavailableError(absl::StrCat("USB HID read failed: ", std::strerror(errno)));
    }
    response.resize(static_cast<size_t>(read_bytes));
    return response;
  }
}

}  // namespace robot::comm::usb_hid
