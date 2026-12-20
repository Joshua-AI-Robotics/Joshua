#include "robot/comm/usb_hid/hidraw_transport.h"

#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#include "absl/status/status.h"
#include "gtest/gtest.h"

namespace robot::comm::usb_hid {
namespace {

namespace fs = std::filesystem;

class ScopedTempDir {
 public:
  ScopedTempDir() {
    std::string pattern = "/tmp/hidraw_test_XXXXXX";
    char* created = ::mkdtemp(pattern.data());
    if (created) path_ = created;
  }
  ~ScopedTempDir() {
    if (!path_.empty()) fs::remove_all(path_);
  }
  const fs::path& path() const {
    return path_;
  }

 private:
  fs::path path_;
};

TEST(HidrawTransportTest, ResolvesMatchingDeviceFromSysfsUevent) {
  ScopedTempDir temp;
  ASSERT_FALSE(temp.path().empty());
  fs::create_directories(temp.path() / "hidraw0/device");
  fs::create_directories(temp.path() / "hidraw2/device");
  {
    std::ofstream out(temp.path() / "hidraw0/device/uevent");
    out << "DRIVER=hid-generic\nHID_ID=0003:00001234:00005678\n";
  }
  {
    std::ofstream out(temp.path() / "hidraw2/device/uevent");
    out << "DRIVER=hid-generic\nHID_ID=0003:00002123:00001010\n";
  }

  auto resolved =
      HidrawMessageTransport::ResolveHidrawDevicePath(0x2123, 0x1010, temp.path().string());
  ASSERT_TRUE(resolved.ok()) << resolved.status();
  EXPECT_EQ(*resolved, "/dev/hidraw2");
}

TEST(HidrawTransportTest, ReturnsNotFoundWhenVidPidAbsent) {
  ScopedTempDir temp;
  ASSERT_FALSE(temp.path().empty());
  fs::create_directories(temp.path() / "hidraw0/device");
  {
    std::ofstream out(temp.path() / "hidraw0/device/uevent");
    out << "HID_ID=0003:00001111:00002222\n";
  }

  auto resolved =
      HidrawMessageTransport::ResolveHidrawDevicePath(0x2123, 0x1010, temp.path().string());
  EXPECT_EQ(resolved.status().code(), absl::StatusCode::kNotFound);
}

TEST(HidrawTransportTest, SendAndExchangeOverSocketPair) {
  int fds[2] = {-1, -1};
  ASSERT_EQ(::socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, fds), 0);

  auto transport = HidrawMessageTransport::CreateFromFdForTesting(fds[0], 200);
  ASSERT_TRUE(transport.ok()) << transport.status();

  const std::vector<uint8_t> report = {0x02, 0x10, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
  ASSERT_TRUE((*transport)->Send(report).ok());

  std::vector<uint8_t> received(8, 0);
  ASSERT_EQ(::read(fds[1], received.data(), received.size()), 8);
  EXPECT_EQ(received, report);

  const std::vector<uint8_t> reply = {0xAA, 0xBB};
  ASSERT_EQ(::write(fds[1], reply.data(), reply.size()), 2);
  auto exchanged = (*transport)->Exchange(report);
  ASSERT_TRUE(exchanged.ok()) << exchanged.status();
  EXPECT_EQ(*exchanged, reply);

  (*transport)->Close();
  EXPECT_EQ((*transport)->Send(report).code(), absl::StatusCode::kFailedPrecondition);
  ::close(fds[1]);
}

TEST(HidrawTransportTest, RejectsEmptyOrOversizedReports) {
  int fds[2] = {-1, -1};
  ASSERT_EQ(::socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, fds), 0);
  auto transport = HidrawMessageTransport::CreateFromFdForTesting(fds[0], 50);
  ASSERT_TRUE(transport.ok());

  EXPECT_EQ((*transport)->Send({}).code(), absl::StatusCode::kInvalidArgument);
  std::vector<uint8_t> oversized(4097, 0x01);
  EXPECT_EQ((*transport)->Send(oversized).code(), absl::StatusCode::kInvalidArgument);

  ::close(fds[1]);
}

}  // namespace
}  // namespace robot::comm::usb_hid
