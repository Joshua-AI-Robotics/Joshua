#include "robot/perception/camera/libcamera_camera.h"

#include <glog/logging.h>
#include <libcamera/libcamera.h>
#include <sys/mman.h>

#include <array>
#include <chrono>
#include <cstring>
#include <limits>
#include <type_traits>
#include <utility>

#include "absl/strings/str_cat.h"

namespace robot::perception {
namespace {
constexpr uint32_t kDefaultBufferCount = 4;
constexpr uint32_t kMaxConsecutiveFrameErrors = 8;
constexpr auto kFrameTimeout = std::chrono::milliseconds(2000);
constexpr auto kStopPollInterval = std::chrono::milliseconds(50);

template <typename T, typename = void>
struct HasFrameStartup : std::false_type {};

template <typename T>
struct HasFrameStartup<T, std::void_t<decltype(T::FrameStartup)>> : std::true_type {};

template <typename Metadata>
bool IsStartupFrame(typename Metadata::Status status) {
  if constexpr (HasFrameStartup<Metadata>::value) {
    return status == Metadata::FrameStartup;
  } else {
    static_cast<void>(status);
    return false;
  }
}
}  // namespace

absl::Status ValidateLibcameraConfig(const LibcameraConfig& config) {
  if (!config.width() || !config.height()) {
    return absl::InvalidArgumentError("libcamera_config width and height must be positive.");
  }
  if (!config.fps() || config.fps() > 1000) {
    return absl::InvalidArgumentError("libcamera_config.fps must be 1..1000.");
  }
  if (config.buffer_count() != 0 && (config.buffer_count() < 2 || config.buffer_count() > 16)) {
    return absl::InvalidArgumentError("libcamera_config.buffer_count must be 0 or 2..16.");
  }
  return absl::OkStatus();
}

int64_t ComputeFrameDurationUs(uint32_t fps) {
  return 1'000'000LL / static_cast<int64_t>(fps);
}

absl::Status PackBgr8Frame(const uint8_t* src,
                           size_t src_size,
                           uint32_t width,
                           uint32_t height,
                           uint32_t stride,
                           std::string* out) {
  if (!src || !out) {
    return absl::InvalidArgumentError("Null frame buffer pointer.");
  }
  if (!width || !height) {
    return absl::InvalidArgumentError("Frame dimensions must be positive.");
  }
  constexpr uint64_t kBytesPerPixel = 3;
  const uint64_t row_bytes = static_cast<uint64_t>(width) * kBytesPerPixel;
  if (row_bytes > std::numeric_limits<size_t>::max() || stride < row_bytes) {
    return absl::InvalidArgumentError("Frame stride is smaller than row width.");
  }
  const uint64_t min_src_size =
      row_bytes + static_cast<uint64_t>(height - 1) * static_cast<uint64_t>(stride);
  if (src_size < min_src_size) {
    return absl::InternalError("Captured frame buffer is smaller than negotiated dimensions.");
  }
  const uint64_t total_bytes = row_bytes * static_cast<uint64_t>(height);
  if (total_bytes > std::numeric_limits<size_t>::max()) {
    return absl::InvalidArgumentError("Frame byte size overflows size_t.");
  }

  const auto packed_size = static_cast<size_t>(total_bytes);
  const auto row_size = static_cast<size_t>(row_bytes);
  if (stride == row_bytes) {
    out->assign(reinterpret_cast<const char*>(src), packed_size);
    return absl::OkStatus();
  }
  out->resize(packed_size);
  char* dst = out->data();
  for (uint32_t y = 0; y < height; ++y) {
    std::memcpy(dst + static_cast<size_t>(y) * row_size,
                src + static_cast<size_t>(y) * static_cast<size_t>(stride),
                row_size);
  }
  return absl::OkStatus();
}

LibcameraCamera::LibcameraCamera(const SinglePerception& camera_config)
    : id_(camera_config.sensor_name()), config_(camera_config.libcamera_config()) {}

LibcameraCamera::~LibcameraCamera() {
  std::lock_guard<std::mutex> lock(lifecycle_mutex_);
  const absl::Status status = TeardownLocked();
  if (!status.ok()) {
    LOG(ERROR) << "LibcameraCamera teardown failed in destructor for " << id_ << ": " << status;
  }
}

std::string LibcameraCamera::GetId() {
  return id_;
}

absl::Status LibcameraCamera::Init() {
  std::lock_guard<std::mutex> lock(lifecycle_mutex_);
  if (stopping_.load()) return absl::CancelledError("Camera stopped");
  const absl::Status config_status = ValidateLibcameraConfig(config_);
  if (!config_status.ok()) return config_status;

  if (started_) return absl::OkStatus();
  tearing_down_.store(false);

  auto fail = [&](absl::Status status) -> absl::Status {
    (void)TeardownLocked();
    return status;
  };

  camera_manager_ = std::make_unique<libcamera::CameraManager>();
  if (int rc = camera_manager_->start(); rc != 0) {
    return fail(absl::InternalError(
        absl::StrCat("Failed to start libcamera CameraManager for ", id_, ": ", rc)));
  }

  absl::Status select_error;
  {
    const auto cameras = camera_manager_->cameras();
    if (cameras.empty()) {
      select_error =
          absl::UnavailableError(absl::StrCat("No libcamera cameras available for ", id_));
    } else if (!config_.camera_id().empty()) {
      std::string available_ids;
      for (const auto& cam : cameras) {
        if (!available_ids.empty()) available_ids += ", ";
        available_ids += cam->id();
        if (cam->id() == config_.camera_id()) {
          camera_ = cam;
          break;
        }
      }
      if (!camera_) {
        select_error =
            absl::UnavailableError(absl::StrCat("Configured libcamera camera_id not found for ",
                                                id_,
                                                ": ",
                                                config_.camera_id(),
                                                " (available: ",
                                                available_ids,
                                                ")"));
      }
    } else if (config_.index() < cameras.size()) {
      camera_ = cameras[config_.index()];
    } else {
      select_error = absl::UnavailableError(
          absl::StrCat("libcamera index ", config_.index(), " out of range for ", id_));
    }
  }
  if (!select_error.ok()) {
    return fail(select_error);
  }

  if (int rc = camera_->acquire(); rc != 0) {
    return fail(absl::UnavailableError(
        absl::StrCat("Failed to acquire libcamera device ", camera_->id(), ": ", rc)));
  }
  camera_acquired_ = true;

  auto cam_config = camera_->generateConfiguration({libcamera::StreamRole::VideoRecording});
  if (!cam_config || cam_config->empty()) {
    return fail(
        absl::InternalError(absl::StrCat("Failed to generate libcamera configuration for ", id_)));
  }

  auto& stream_cfg = cam_config->at(0);
  // libcamera formats::RGB888 (DRM RG24) is stored as [B, G, R] bytes in memory.
  stream_cfg.pixelFormat = libcamera::formats::RGB888;
  stream_cfg.size.width = config_.width();
  stream_cfg.size.height = config_.height();
  stream_cfg.bufferCount = config_.buffer_count() ? config_.buffer_count() : kDefaultBufferCount;

  const auto validation = cam_config->validate();
  if (validation == libcamera::CameraConfiguration::Invalid) {
    return fail(absl::InvalidArgumentError(
        absl::StrCat("Invalid libcamera stream configuration for ", id_)));
  }
  if (stream_cfg.pixelFormat != libcamera::formats::RGB888) {
    return fail(absl::FailedPreconditionError(absl::StrCat("libcamera device ",
                                                           camera_->id(),
                                                           " did not negotiate RGB888 (got ",
                                                           stream_cfg.pixelFormat.toString(),
                                                           ")")));
  }

  if (int rc = camera_->configure(cam_config.get()); rc != 0) {
    return fail(absl::InternalError(
        absl::StrCat("Failed to configure libcamera device ", camera_->id(), ": ", rc)));
  }

  stream_ = stream_cfg.stream();
  negotiated_width_ = stream_cfg.size.width;
  negotiated_height_ = stream_cfg.size.height;
  negotiated_stride_ = stream_cfg.stride;

  allocator_ = std::make_unique<libcamera::FrameBufferAllocator>(camera_);
  if (int rc = allocator_->allocate(stream_); rc < 0) {
    return fail(absl::InternalError(
        absl::StrCat("Failed to allocate libcamera buffers for ", id_, ": ", rc)));
  }

  const auto& buffers = allocator_->buffers(stream_);
  if (buffers.empty()) {
    return fail(absl::InternalError(absl::StrCat("libcamera allocated zero buffers for ", id_)));
  }

  for (const auto& buffer : buffers) {
    if (buffer->planes().size() != 1) {
      return fail(absl::FailedPreconditionError(
          absl::StrCat("Expected single-planar RGB888 buffer for ", id_)));
    }
    const auto& plane = buffer->planes()[0];
    const size_t map_length = static_cast<size_t>(plane.offset) + static_cast<size_t>(plane.length);
    void* base = mmap(nullptr, map_length, PROT_READ, MAP_SHARED, plane.fd.get(), 0);
    if (base == MAP_FAILED) {
      return fail(absl::InternalError(absl::StrCat("mmap failed for libcamera buffer on ", id_)));
    }
    mapped_buffers_[buffer.get()] = MappedBuffer{
        base,
        map_length,
        static_cast<const uint8_t*>(base) + plane.offset,
        plane.length,
    };

    auto request = camera_->createRequest();
    if (!request) {
      return fail(
          absl::InternalError(absl::StrCat("Failed to create libcamera request for ", id_)));
    }
    if (int rc = request->addBuffer(stream_, buffer.get()); rc < 0) {
      return fail(absl::InternalError(
          absl::StrCat("Failed to attach libcamera buffer to request for ", id_, ": ", rc)));
    }
    requests_.push_back(std::move(request));
  }

  camera_->requestCompleted.connect(this, &LibcameraCamera::OnRequestComplete);
  signal_connected_ = true;

  libcamera::ControlList controls(camera_->controls());
  const int64_t frame_duration_us = ComputeFrameDurationUs(config_.fps());
  const std::array<int64_t, 2> limits = {frame_duration_us, frame_duration_us};
  controls.set(libcamera::controls::FrameDurationLimits, libcamera::Span<const int64_t, 2>(limits));

  if (int rc = camera_->start(&controls); rc != 0) {
    return fail(absl::InternalError(
        absl::StrCat("Failed to start libcamera device ", camera_->id(), ": ", rc)));
  }
  started_ = true;

  for (auto& request : requests_) {
    if (int rc = camera_->queueRequest(request.get()); rc < 0) {
      return fail(absl::InternalError(
          absl::StrCat("Failed to queue libcamera request for ", id_, ": ", rc)));
    }
  }

  LOG(INFO) << "libcamera initialized for " << id_ << " (" << camera_->id()
            << "): " << negotiated_width_ << "x" << negotiated_height_
            << " stride=" << negotiated_stride_ << " requested_fps=" << config_.fps()
            << " buffers=" << buffers.size();
  return absl::OkStatus();
}

void LibcameraCamera::OnRequestComplete(libcamera::Request* request) {
  if (!request || stopping_.load() || tearing_down_.load() ||
      request->status() != libcamera::Request::RequestComplete) {
    return;
  }
  const auto it = request->buffers().find(stream_);
  if (it != request->buffers().end() && it->second) {
    const auto status = it->second->metadata().status;
    const bool is_startup = IsStartupFrame<libcamera::FrameMetadata>(status);
    if (is_startup || status == libcamera::FrameMetadata::FrameError) {
      bool allow_retry = is_startup;
      if (status == libcamera::FrameMetadata::FrameError) {
        std::lock_guard<std::mutex> lock(frame_mutex_);
        if (consecutive_frame_errors_ < kMaxConsecutiveFrameErrors) {
          ++consecutive_frame_errors_;
          allow_retry = true;
        }
      }
      if (allow_retry) {
        request->reuse(libcamera::Request::ReuseBuffers);
        if (int rc = camera_->queueRequest(request); rc < 0) {
          LOG(WARNING) << "Failed to requeue dropped libcamera request for " << id_ << ": " << rc;
        }
        return;
      }
    }
  }
  libcamera::Request* requeue = nullptr;
  {
    std::lock_guard<std::mutex> lock(frame_mutex_);
    if (stopping_.load() || tearing_down_.load()) return;
    if (it != request->buffers().end() && it->second &&
        it->second->metadata().status == libcamera::FrameMetadata::FrameSuccess) {
      consecutive_frame_errors_ = 0;
    }
    requeue = pending_request_;
    pending_request_ = request;
  }
  frame_cv_.notify_one();
  if (requeue && !stopping_.load() && !tearing_down_.load()) {
    requeue->reuse(libcamera::Request::ReuseBuffers);
    if (int rc = camera_->queueRequest(requeue); rc < 0) {
      LOG(WARNING) << "Failed to requeue superseded libcamera request for " << id_ << ": " << rc;
    }
  }
}

absl::StatusOr<PerceptionPacket> LibcameraCamera::GetData() {
  std::lock_guard<std::mutex> lock(lifecycle_mutex_);
  if (stopping_.load()) return absl::CancelledError("Camera stopped");
  if (!started_) return absl::FailedPreconditionError("Camera requires Init before read");

  const auto deadline = std::chrono::steady_clock::now() + kFrameTimeout;
  libcamera::Request* request = nullptr;
  {
    std::unique_lock<std::mutex> frame_lock(frame_mutex_);
    while (!pending_request_) {
      if (stopping_.load()) return absl::CancelledError("Camera stopped");
      const auto now = std::chrono::steady_clock::now();
      if (now >= deadline) {
        return absl::DeadlineExceededError(
            absl::StrCat("Timed out waiting for libcamera frame from ", id_));
      }
      const auto wait_until = std::min(now + kStopPollInterval, deadline);
      frame_cv_.wait_until(frame_lock, wait_until);
    }
    request = pending_request_;
    pending_request_ = nullptr;
  }

  auto requeue = [&]() -> absl::Status {
    if (stopping_.load() || tearing_down_.load()) return absl::OkStatus();
    request->reuse(libcamera::Request::ReuseBuffers);
    if (int rc = camera_->queueRequest(request); rc < 0) {
      return absl::InternalError(
          absl::StrCat("Failed to requeue libcamera request for ", id_, ": ", rc));
    }
    return absl::OkStatus();
  };

  if (stopping_.load()) return absl::CancelledError("Camera stopped");

  const auto it = request->buffers().find(stream_);
  if (it == request->buffers().end() || !it->second) {
    (void)requeue();
    return absl::InternalError(
        absl::StrCat("Completed libcamera request missing buffer for ", id_));
  }
  const libcamera::FrameBuffer* buffer = it->second;
  const auto& metadata = buffer->metadata();
  if (metadata.status != libcamera::FrameMetadata::FrameSuccess || metadata.planes().empty()) {
    (void)requeue();
    return absl::InternalError(absl::StrCat("libcamera frame capture failed for ",
                                            id_,
                                            " (status=",
                                            static_cast<int>(metadata.status),
                                            ", planes=",
                                            metadata.planes().size(),
                                            ")"));
  }
  const auto map_it = mapped_buffers_.find(buffer);
  if (map_it == mapped_buffers_.end()) {
    (void)requeue();
    return absl::InternalError(absl::StrCat("libcamera buffer mapping missing for ", id_));
  }

  const size_t bytes_used =
      std::min(static_cast<size_t>(metadata.planes()[0].bytesused), map_it->second.data_length);
  const double acquisition_time = RobotTime();

  reusable_packet_.Clear();
  reusable_packet_.set_perception_id(id_);
  reusable_packet_.set_timestamp(acquisition_time);
  auto* image_data = reusable_packet_.mutable_image();
  image_data->set_width(static_cast<int32_t>(negotiated_width_));
  image_data->set_height(static_cast<int32_t>(negotiated_height_));
  image_data->set_channels(3);
  image_data->set_encoding("bgr8");

  const absl::Status pack_status = PackBgr8Frame(map_it->second.data,
                                                 bytes_used,
                                                 negotiated_width_,
                                                 negotiated_height_,
                                                 negotiated_stride_,
                                                 image_data->mutable_data());
  const absl::Status requeue_status = requeue();
  if (!pack_status.ok()) {
    reusable_packet_.Clear();
    return pack_status;
  }
  if (!requeue_status.ok()) {
    reusable_packet_.Clear();
    return requeue_status;
  }
  return reusable_packet_;
}

absl::Status LibcameraCamera::Teardown() {
  std::lock_guard<std::mutex> lock(lifecycle_mutex_);
  return TeardownLocked();
}

void LibcameraCamera::ClearMappings() {
  for (auto& [buffer, mapping] : mapped_buffers_) {
    (void)buffer;
    if (mapping.base && mapping.base != MAP_FAILED && mapping.map_length > 0) {
      munmap(mapping.base, mapping.map_length);
    }
  }
  mapped_buffers_.clear();
}

absl::Status LibcameraCamera::TeardownLocked() {
  tearing_down_.store(true);
  {
    std::lock_guard<std::mutex> frame_lock(frame_mutex_);
    pending_request_ = nullptr;
    consecutive_frame_errors_ = 0;
  }
  int stop_rc = 0;
  if (camera_ && started_) {
    stop_rc = camera_->stop();
    started_ = false;
  }
  if (camera_ && signal_connected_) {
    camera_->requestCompleted.disconnect(this, &LibcameraCamera::OnRequestComplete);
    signal_connected_ = false;
  }
  requests_.clear();
  ClearMappings();
  allocator_.reset();
  stream_ = nullptr;
  negotiated_width_ = 0;
  negotiated_height_ = 0;
  negotiated_stride_ = 0;
  if (camera_ && camera_acquired_) {
    camera_->release();
    camera_acquired_ = false;
  }
  camera_.reset();
  if (camera_manager_) {
    camera_manager_->stop();
    camera_manager_.reset();
  }
  if (stop_rc != 0) {
    return absl::InternalError(
        absl::StrCat("Failed to stop libcamera device for ", id_, ": ", stop_rc));
  }
  return absl::OkStatus();
}

}  // namespace robot::perception
