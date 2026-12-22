#pragma once

#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "absl/status/status.h"
#include "absl/status/statusor.h"
#include "robot/perception/interfaces/camera_interface.h"
#include "robot/perception/proto/perception.pb.h"
#include "robot/perception/proto/perception_packet.pb.h"

namespace libcamera {
class Camera;
class CameraManager;
class FrameBuffer;
class FrameBufferAllocator;
class Request;
class Stream;
}  // namespace libcamera

namespace robot::perception {

absl::Status ValidateLibcameraConfig(const LibcameraConfig& config);
int64_t ComputeFrameDurationUs(uint32_t fps);
absl::Status PackBgr8Frame(const uint8_t* src,
                           size_t src_size,
                           uint32_t width,
                           uint32_t height,
                           uint32_t stride,
                           std::string* out);

class LibcameraCamera : public CameraInterface {
 public:
  explicit LibcameraCamera(const SinglePerception& camera_config);
  ~LibcameraCamera() override;

  absl::Status Init() override;
  std::string GetId() override;
  absl::StatusOr<PerceptionPacket> GetData() override;
  void RequestStop() noexcept override {
    stopping_.store(true);
  }
  absl::Status Teardown() override;

 private:
  struct MappedBuffer {
    void* base = nullptr;
    size_t map_length = 0;
    const uint8_t* data = nullptr;
    size_t data_length = 0;
  };

  void OnRequestComplete(libcamera::Request* request);
  absl::Status TeardownLocked();
  void ClearMappings();

  std::string id_;
  LibcameraConfig config_;
  std::atomic<bool> stopping_{false};
  std::atomic<bool> tearing_down_{false};

  std::mutex lifecycle_mutex_;
  std::mutex frame_mutex_;
  std::condition_variable frame_cv_;
  libcamera::Request* pending_request_ = nullptr;

  std::unique_ptr<libcamera::CameraManager> camera_manager_;
  std::shared_ptr<libcamera::Camera> camera_;
  libcamera::Stream* stream_ = nullptr;
  std::unique_ptr<libcamera::FrameBufferAllocator> allocator_;
  std::vector<std::unique_ptr<libcamera::Request>> requests_;
  std::map<const libcamera::FrameBuffer*, MappedBuffer> mapped_buffers_;

  uint32_t negotiated_width_ = 0;
  uint32_t negotiated_height_ = 0;
  uint32_t negotiated_stride_ = 0;
  uint32_t consecutive_frame_errors_ = 0;
  bool started_ = false;
  bool signal_connected_ = false;
  bool camera_acquired_ = false;
  PerceptionPacket reusable_packet_;
};

}  // namespace robot::perception
