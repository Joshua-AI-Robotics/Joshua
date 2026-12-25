#include "robot/perception/camera/libcamera_camera.h"

#include <cstdint>
#include <string>
#include <vector>

#include "absl/status/status.h"
#include "gtest/gtest.h"

namespace robot::perception {
namespace {

TEST(LibcameraCameraTest, ValidatesDimensionsFpsAndBufferCount) {
  LibcameraConfig cfg;
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_width(640);
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_height(480);
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_fps(0);
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_fps(1001);
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_fps(30);
  EXPECT_TRUE(ValidateLibcameraConfig(cfg).ok());

  cfg.set_buffer_count(1);
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_buffer_count(17);
  EXPECT_EQ(ValidateLibcameraConfig(cfg).code(), absl::StatusCode::kInvalidArgument);

  cfg.set_buffer_count(2);
  EXPECT_TRUE(ValidateLibcameraConfig(cfg).ok());

  cfg.set_buffer_count(16);
  EXPECT_TRUE(ValidateLibcameraConfig(cfg).ok());
}

TEST(LibcameraCameraTest, ComputesFrameDurationInMicroseconds) {
  EXPECT_EQ(ComputeFrameDurationUs(30), 33333);
  EXPECT_EQ(ComputeFrameDurationUs(25), 40000);
  EXPECT_EQ(ComputeFrameDurationUs(1), 1000000);
}

TEST(LibcameraCameraTest, PacksContiguousFrameWithoutStridePadding) {
  const std::vector<uint8_t> src = {
      1,
      2,
      3,
      4,
      5,
      6,
      7,
      8,
      9,
      10,
      11,
      12,
  };
  std::string out;
  ASSERT_TRUE(PackBgr8Frame(src.data(), src.size(), 2, 2, 6, &out).ok());
  EXPECT_EQ(out.size(), src.size());
  EXPECT_EQ(std::vector<uint8_t>(out.begin(), out.end()), src);
}

TEST(LibcameraCameraTest, PacksStridedRowsAndDropsPadding) {
  const std::vector<uint8_t> src = {
      1,
      2,
      3,
      4,
      5,
      6,
      0xAA,
      0xBB,
      7,
      8,
      9,
      10,
      11,
      12,
      0xCC,
      0xDD,
  };
  const std::vector<uint8_t> expected = {
      1,
      2,
      3,
      4,
      5,
      6,
      7,
      8,
      9,
      10,
      11,
      12,
  };
  std::string out;
  ASSERT_TRUE(PackBgr8Frame(src.data(), src.size(), 2, 2, 8, &out).ok());
  EXPECT_EQ(std::vector<uint8_t>(out.begin(), out.end()), expected);
}

TEST(LibcameraCameraTest, RejectsInvalidStrideAndShortBuffers) {
  const std::vector<uint8_t> src(16, 0);
  std::string out;
  EXPECT_EQ(PackBgr8Frame(nullptr, 16, 2, 2, 6, &out).code(), absl::StatusCode::kInvalidArgument);
  EXPECT_EQ(PackBgr8Frame(src.data(), 16, 2, 2, 6, nullptr).code(),
            absl::StatusCode::kInvalidArgument);
  EXPECT_EQ(PackBgr8Frame(src.data(), 16, 2, 2, 5, &out).code(),
            absl::StatusCode::kInvalidArgument);
  EXPECT_EQ(PackBgr8Frame(src.data(), 11, 2, 2, 6, &out).code(), absl::StatusCode::kInternal);
  EXPECT_EQ(PackBgr8Frame(src.data(), 13, 2, 2, 8, &out).code(), absl::StatusCode::kInternal);
}

TEST(LibcameraCameraTest, RejectsReadBeforeInitAndStopIsIdempotent) {
  SinglePerception perception;
  perception.set_sensor_name("pi_cam");
  perception.set_sensor_type(IMAGE);
  auto* cfg = perception.mutable_libcamera_config();
  cfg->set_width(640);
  cfg->set_height(480);
  cfg->set_fps(30);

  LibcameraCamera camera(perception);
  EXPECT_EQ(camera.GetId(), "pi_cam");
  EXPECT_EQ(camera.GetData().status().code(), absl::StatusCode::kFailedPrecondition);
  EXPECT_TRUE(camera.Teardown().ok());
  EXPECT_TRUE(camera.Teardown().ok());

  camera.RequestStop();
  EXPECT_EQ(camera.Init().code(), absl::StatusCode::kCancelled);
  EXPECT_EQ(camera.GetData().status().code(), absl::StatusCode::kCancelled);
}

}  // namespace
}  // namespace robot::perception
