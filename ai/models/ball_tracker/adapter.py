from __future__ import annotations

import math
import threading
from typing import Any, List, Optional, Tuple

import cv2
import numpy as np

from ai.inference.adapter import InferenceAdapter
from ai.inference.types import (
    ActionCommand,
    AdapterSpec,
    ChannelRole,
    Observation,
    TriggerMode,
)
from ai.proto.ai_model_pb2 import SingleModel
from config.proto import config_pb2
from ros2.proto import ros2_data_type_pb2

DEFAULT_BLUR_KERNEL_SIZE = 9
DEFAULT_HOUGH_DP = 1.2
DEFAULT_MIN_DIST_FRACTION = 0.15
DEFAULT_CANNY_THRESHOLD = 100.0
DEFAULT_ACCUMULATOR_THRESHOLD = 30.0
DEFAULT_MIN_RADIUS_FRACTION = 0.03
DEFAULT_MAX_RADIUS_FRACTION = 0.45
DEFAULT_CONFIRM_FRAMES = 2
DEFAULT_DEADZONE_X = 0.08
DEFAULT_DEADZONE_Y = 0.08
DEFAULT_PAN_SPEED = 1.0
DEFAULT_TILT_SPEED = 1.0
DEFAULT_MIN_MOVE_FRAMES = 1
DEFAULT_MAX_MOVE_FRAMES = 5
DEFAULT_SETTLE_FRAMES = 2
DEFAULT_HEARTBEAT_FRAMES = 4
TRACKING_GATE_DIAG_FRACTION = 0.25


def _cfg_or_default(cfg: Any, field: str, default: Any) -> Any:
    return getattr(cfg, field) if cfg.HasField(field) else default


class BallTrackerAdapter(InferenceAdapter):
    def __init__(self, single_model: SingleModel, config: config_pb2.Config):
        super().__init__(single_model, config)
        cfg = single_model.ball_tracker_config
        self._blur_kernel_size = _cfg_or_default(
            cfg, "blur_kernel_size", DEFAULT_BLUR_KERNEL_SIZE
        )
        self._hough_dp = _cfg_or_default(cfg, "hough_dp", DEFAULT_HOUGH_DP)
        self._min_dist_fraction = _cfg_or_default(
            cfg, "min_dist_fraction", DEFAULT_MIN_DIST_FRACTION
        )
        self._canny_threshold = _cfg_or_default(
            cfg, "canny_threshold", DEFAULT_CANNY_THRESHOLD
        )
        self._accumulator_threshold = _cfg_or_default(
            cfg, "accumulator_threshold", DEFAULT_ACCUMULATOR_THRESHOLD
        )
        self._min_radius_fraction = _cfg_or_default(
            cfg, "min_radius_fraction", DEFAULT_MIN_RADIUS_FRACTION
        )
        self._max_radius_fraction = _cfg_or_default(
            cfg, "max_radius_fraction", DEFAULT_MAX_RADIUS_FRACTION
        )
        self._confirm_frames = _cfg_or_default(
            cfg, "confirm_frames", DEFAULT_CONFIRM_FRAMES
        )
        self._deadzone_x = _cfg_or_default(cfg, "deadzone_x", DEFAULT_DEADZONE_X)
        self._deadzone_y = _cfg_or_default(cfg, "deadzone_y", DEFAULT_DEADZONE_Y)
        self._pan_speed = _cfg_or_default(cfg, "pan_speed", DEFAULT_PAN_SPEED)
        self._tilt_speed = _cfg_or_default(cfg, "tilt_speed", DEFAULT_TILT_SPEED)
        self._min_move_frames = _cfg_or_default(
            cfg, "min_move_frames", DEFAULT_MIN_MOVE_FRAMES
        )
        self._max_move_frames = _cfg_or_default(
            cfg, "max_move_frames", DEFAULT_MAX_MOVE_FRAMES
        )
        self._settle_frames = _cfg_or_default(
            cfg, "settle_frames", DEFAULT_SETTLE_FRAMES
        )
        self._heartbeat_frames = _cfg_or_default(
            cfg, "heartbeat_frames", DEFAULT_HEARTBEAT_FRAMES
        )
        self._invert_pan = bool(cfg.invert_pan)
        self._invert_tilt = bool(cfg.invert_tilt)

        self._pan_frames_left = 0
        self._tilt_frames_left = 0
        self._active_pan = 0.0
        self._active_tilt = 0.0
        self._must_stop = False
        self._settle_left = 0
        self._idle_frames = 0
        self._confirm_count = 0
        self._last_center: Optional[Tuple[float, float]] = None
        self._lock = threading.Lock()

    def spec(self) -> AdapterSpec:
        return AdapterSpec(
            trigger_mode=TriggerMode.EVENT,
            min_subscriptions=1,
            min_publishers=2,
        )

    def validate(self) -> None:
        node = self._single_model.node
        if not any(
            sub.ros2_data_type == ros2_data_type_pb2.Ros2DataType.IMAGE
            for sub in node.subscriptions
        ):
            raise ValueError("BallTracker requires an IMAGE subscription.")
        if self._num_publishers != 2:
            raise ValueError(
                "BallTracker requires exactly 2 FLOAT32 publishers (pan, tilt), "
                f"got {self._num_publishers}."
            )
        for index, pub in enumerate(node.publishers):
            if pub.ros2_data_type != ros2_data_type_pb2.Ros2DataType.FLOAT32:
                raise ValueError(
                    f"BallTracker publisher[{index}] must use FLOAT32."
                )

        if self._blur_kernel_size < 1 or self._blur_kernel_size % 2 == 0:
            raise ValueError("blur_kernel_size must be an odd integer >= 1.")
        if not (math.isfinite(self._hough_dp) and self._hough_dp >= 1.0):
            raise ValueError("hough_dp must be >= 1.0.")
        if not (
            math.isfinite(self._min_dist_fraction)
            and 0.0 < self._min_dist_fraction <= 1.0
        ):
            raise ValueError("min_dist_fraction must be in (0, 1].")
        if not (
            math.isfinite(self._canny_threshold) and self._canny_threshold > 0.0
        ):
            raise ValueError("canny_threshold must be > 0.")
        if not (
            math.isfinite(self._accumulator_threshold)
            and self._accumulator_threshold > 0.0
        ):
            raise ValueError("accumulator_threshold must be > 0.")
        if not (
            math.isfinite(self._min_radius_fraction)
            and 0.0 < self._min_radius_fraction < 0.5
        ):
            raise ValueError("min_radius_fraction must be in (0, 0.5).")
        if not (
            math.isfinite(self._max_radius_fraction)
            and 0.0 < self._max_radius_fraction <= 0.5
        ):
            raise ValueError("max_radius_fraction must be in (0, 0.5].")
        if self._min_radius_fraction >= self._max_radius_fraction:
            raise ValueError(
                "min_radius_fraction must be smaller than max_radius_fraction."
            )
        if self._confirm_frames < 1:
            raise ValueError("confirm_frames must be >= 1.")
        if not (math.isfinite(self._deadzone_x) and 0.0 <= self._deadzone_x < 1.0):
            raise ValueError("deadzone_x must be in [0, 1).")
        if not (math.isfinite(self._deadzone_y) and 0.0 <= self._deadzone_y < 1.0):
            raise ValueError("deadzone_y must be in [0, 1).")
        if not (math.isfinite(self._pan_speed) and 0.0 < self._pan_speed <= 1.0):
            raise ValueError("pan_speed must be in (0, 1].")
        if not (math.isfinite(self._tilt_speed) and 0.0 < self._tilt_speed <= 1.0):
            raise ValueError("tilt_speed must be in (0, 1].")
        if self._min_move_frames < 1:
            raise ValueError("min_move_frames must be >= 1.")
        if self._max_move_frames < self._min_move_frames:
            raise ValueError("max_move_frames must be >= min_move_frames.")
        if self._heartbeat_frames < 1:
            raise ValueError("heartbeat_frames must be >= 1.")

    def on_observation(
        self, observation: Observation
    ) -> Optional[List[ActionCommand]]:
        if observation.role != ChannelRole.IMAGE:
            return None
        gray = self._to_blurred_gray(observation.payload)
        if gray is None:
            return None

        with self._lock:
            if self._pan_frames_left > 0 or self._tilt_frames_left > 0:
                return self._step_active_pulse()

            if self._must_stop:
                self._must_stop = False
                self._idle_frames = 0
                if self._settle_left > 0:
                    self._settle_left -= 1
                return self._commands(0.0, 0.0)

            if self._settle_left > 0:
                self._settle_left -= 1
                return self._maybe_idle_heartbeat()

            center = self._detect_ball(gray)
            if center is None:
                self._confirm_count = 0
                self._last_center = None
                return self._maybe_idle_heartbeat()

            if self._is_consistent_detection(center, gray.shape):
                self._confirm_count += 1
            else:
                self._confirm_count = 1
            self._last_center = center

            if self._confirm_count < self._confirm_frames:
                return self._maybe_idle_heartbeat()

            err_x, err_y = self._compute_center_error(center, gray.shape)
            return self._start_pulse(err_x, err_y)

    def _to_blurred_gray(self, payload: object) -> Optional[np.ndarray]:
        if not isinstance(payload, np.ndarray) or payload.size == 0:
            return None
        if payload.ndim == 2:
            gray = payload
        elif payload.ndim == 3 and payload.shape[2] >= 3:
            gray = cv2.cvtColor(payload[:, :, :3], cv2.COLOR_RGB2GRAY)
        elif payload.ndim == 3 and payload.shape[2] == 1:
            gray = payload[:, :, 0]
        else:
            return None

        if gray.dtype != np.uint8:
            gray = np.clip(gray, 0, 255).astype(np.uint8)
        if self._blur_kernel_size > 1:
            gray = cv2.GaussianBlur(
                gray, (self._blur_kernel_size, self._blur_kernel_size), 2.0
            )
        return gray

    def _detect_ball(self, gray: np.ndarray) -> Optional[Tuple[float, float]]:
        height, width = gray.shape[:2]
        min_dim = min(height, width)
        min_dist = max(1.0, self._min_dist_fraction * min_dim)
        min_radius = max(1, int(round(self._min_radius_fraction * min_dim)))
        max_radius = max(
            min_radius + 1, int(round(self._max_radius_fraction * min_dim))
        )

        circles = cv2.HoughCircles(
            gray,
            cv2.HOUGH_GRADIENT,
            dp=self._hough_dp,
            minDist=min_dist,
            param1=self._canny_threshold,
            param2=self._accumulator_threshold,
            minRadius=min_radius,
            maxRadius=max_radius,
        )
        if circles is None or circles.size == 0:
            return None

        candidates = circles[0]
        if self._last_center is not None and len(candidates) > 1:
            max_jump = TRACKING_GATE_DIAG_FRACTION * math.hypot(width, height)
            for cx, cy, _ in candidates:
                dist = math.hypot(
                    float(cx) - self._last_center[0],
                    float(cy) - self._last_center[1],
                )
                if dist <= max_jump:
                    return (float(cx), float(cy))

        cx, cy, _ = candidates[0]
        return (float(cx), float(cy))

    def _is_consistent_detection(
        self, center: Tuple[float, float], shape: Tuple[int, ...]
    ) -> bool:
        if self._last_center is None:
            return False
        height, width = shape[:2]
        max_jump = TRACKING_GATE_DIAG_FRACTION * math.hypot(width, height)
        dist = math.hypot(
            center[0] - self._last_center[0], center[1] - self._last_center[1]
        )
        return dist <= max_jump

    def _compute_center_error(
        self, center: Tuple[float, float], shape: Tuple[int, ...]
    ) -> Tuple[float, float]:
        height, width = shape[:2]
        cx, cy = center
        err_x = (cx - width / 2.0) / (width / 2.0)
        err_y = (height / 2.0 - cy) / (height / 2.0)
        if self._invert_pan:
            err_x = -err_x
        if self._invert_tilt:
            err_y = -err_y
        return (err_x, err_y)

    def _step_active_pulse(self) -> List[ActionCommand]:
        pan_cmd = self._active_pan if self._pan_frames_left > 0 else 0.0
        tilt_cmd = self._active_tilt if self._tilt_frames_left > 0 else 0.0
        if self._pan_frames_left > 0:
            self._pan_frames_left -= 1
        if self._tilt_frames_left > 0:
            self._tilt_frames_left -= 1

        if self._pan_frames_left == 0 and self._tilt_frames_left == 0:
            self._must_stop = True
            self._settle_left = self._settle_frames
        self._idle_frames = 0
        return self._commands(pan_cmd, tilt_cmd)

    def _start_pulse(
        self, err_x: float, err_y: float
    ) -> Optional[List[ActionCommand]]:
        pan_cmd, pan_frames = self._axis_pulse(
            err_x, self._deadzone_x, self._pan_speed
        )
        tilt_cmd, tilt_frames = self._axis_pulse(
            err_y, self._deadzone_y, self._tilt_speed
        )

        if pan_frames == 0 and tilt_frames == 0:
            return self._maybe_idle_heartbeat()

        self._confirm_count = 0
        self._last_center = None
        self._active_pan = pan_cmd
        self._active_tilt = tilt_cmd
        self._pan_frames_left = max(0, pan_frames - 1)
        self._tilt_frames_left = max(0, tilt_frames - 1)
        if self._pan_frames_left == 0 and self._tilt_frames_left == 0:
            self._must_stop = True
            self._settle_left = self._settle_frames
        self._idle_frames = 0
        return self._commands(pan_cmd, tilt_cmd)

    def _axis_pulse(
        self, err: float, deadzone: float, speed: float
    ) -> Tuple[float, int]:
        abs_err = abs(err)
        if abs_err <= deadzone:
            return (0.0, 0)
        cmd = speed if err > 0.0 else -speed
        span = max(1e-6, 1.0 - deadzone)
        fraction = min(1.0, max(0.0, (abs_err - deadzone) / span))
        scaled = self._min_move_frames + fraction * (
            self._max_move_frames - self._min_move_frames
        )
        frames = max(
            self._min_move_frames,
            min(self._max_move_frames, int(round(scaled))),
        )
        return (cmd, frames)

    def _maybe_idle_heartbeat(self) -> Optional[List[ActionCommand]]:
        self._idle_frames += 1
        if self._idle_frames >= self._heartbeat_frames:
            self._idle_frames = 0
            return self._commands(0.0, 0.0)
        return None

    @staticmethod
    def _commands(pan: float, tilt: float) -> List[ActionCommand]:
        return [
            ActionCommand(publisher_index=0, value=float(pan), normalized=False),
            ActionCommand(publisher_index=1, value=float(tilt), normalized=False),
        ]
