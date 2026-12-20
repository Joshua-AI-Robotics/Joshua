import unittest

import cv2
import numpy as np

from ai.inference.types import ChannelRole, Observation
from ai.models.ball_tracker.adapter import BallTrackerAdapter
from ai.proto import ai_model_pb2
from config.proto import config_pb2
from ros2.proto import ros2_data_type_pb2


def _make_config(
    *,
    blur_kernel_size: int = 5,
    hough_dp: float = 1.2,
    min_dist_fraction: float = 0.15,
    canny_threshold: float = 100.0,
    accumulator_threshold: float = 25.0,
    min_radius_fraction: float = 0.03,
    max_radius_fraction: float = 0.45,
    confirm_frames: int = 1,
    deadzone_x: float = 0.08,
    deadzone_y: float = 0.08,
    min_move_frames: int = 1,
    max_move_frames: int = 5,
    settle_frames: int = 2,
    heartbeat_frames: int = 4,
    invert_pan: bool = False,
    invert_tilt: bool = False,
) -> tuple[ai_model_pb2.SingleModel, config_pb2.Config]:
    cfg = config_pb2.Config()
    model = cfg.ai.models.single_models.add()
    model.model_type = ai_model_pb2.ModelType.BALL_TRACKER
    model.node.id = 3
    sub = model.node.subscriptions.add()
    sub.ros2_data_type = ros2_data_type_pb2.Ros2DataType.IMAGE
    sub.topic = "/logitech_c270/image_raw"
    for topic in ("/cheeky_pan/velocity", "/cheeky_tilt/velocity"):
        pub = model.node.publishers.add()
        pub.ros2_data_type = ros2_data_type_pb2.Ros2DataType.FLOAT32
        pub.topic = topic
    ball_cfg = model.ball_tracker_config
    ball_cfg.blur_kernel_size = blur_kernel_size
    ball_cfg.hough_dp = hough_dp
    ball_cfg.min_dist_fraction = min_dist_fraction
    ball_cfg.canny_threshold = canny_threshold
    ball_cfg.accumulator_threshold = accumulator_threshold
    ball_cfg.min_radius_fraction = min_radius_fraction
    ball_cfg.max_radius_fraction = max_radius_fraction
    ball_cfg.confirm_frames = confirm_frames
    ball_cfg.deadzone_x = deadzone_x
    ball_cfg.deadzone_y = deadzone_y
    ball_cfg.pan_speed = 1.0
    ball_cfg.tilt_speed = 1.0
    ball_cfg.min_move_frames = min_move_frames
    ball_cfg.max_move_frames = max_move_frames
    ball_cfg.settle_frames = settle_frames
    ball_cfg.heartbeat_frames = heartbeat_frames
    ball_cfg.invert_pan = invert_pan
    ball_cfg.invert_tilt = invert_tilt
    return model, cfg


def _obs(frame: np.ndarray, ts: int = 1) -> Observation:
    return Observation(
        channel_index=0,
        topic="/logitech_c270/image_raw",
        role=ChannelRole.IMAGE,
        payload=frame,
        timestamp_ns=ts,
    )


def _frame_with_ball(
    cx: int, cy: int, radius: int = 24, width: int = 320, height: int = 240
) -> np.ndarray:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    cv2.circle(img, (cx, cy), radius, (255, 255, 255), -1)
    return img


def _frame_with_square(cx: int, cy: int, size: int = 48) -> np.ndarray:
    img = np.zeros((240, 320, 3), dtype=np.uint8)
    half = size // 2
    cv2.rectangle(
        img, (cx - half, cy - half), (cx + half, cy + half), (255, 255, 255), -1
    )
    return img


class BallTrackerAdapterTest(unittest.TestCase):
    def test_moves_toward_stationary_ball_in_each_quadrant(self):
        cases = [
            (270, 45, 1.0, 1.0),
            (50, 195, -1.0, -1.0),
            (50, 45, -1.0, 1.0),
            (270, 195, 1.0, -1.0),
        ]
        for cx, cy, expected_pan, expected_tilt in cases:
            model, cfg = _make_config(confirm_frames=1)
            adapter = BallTrackerAdapter(model, cfg)
            adapter.validate()
            adapter.initialize()

            cmds = adapter.on_observation(_obs(_frame_with_ball(cx, cy)))
            self.assertIsNotNone(cmds)
            self.assertEqual(cmds[0].value, expected_pan)
            self.assertEqual(cmds[1].value, expected_tilt)

    def test_ignores_non_circular_square_object(self):
        model, cfg = _make_config(confirm_frames=1, heartbeat_frames=1)
        adapter = BallTrackerAdapter(model, cfg)
        adapter.validate()
        adapter.initialize()

        cmds = adapter.on_observation(_obs(_frame_with_square(270, 45)))
        self.assertIsNotNone(cmds)
        self.assertEqual((cmds[0].value, cmds[1].value), (0.0, 0.0))

    def test_centered_ball_stays_within_deadzone(self):
        model, cfg = _make_config(
            confirm_frames=1, deadzone_x=0.1, deadzone_y=0.1, heartbeat_frames=1
        )
        adapter = BallTrackerAdapter(model, cfg)
        adapter.validate()
        adapter.initialize()

        cmds = adapter.on_observation(_obs(_frame_with_ball(162, 120)))
        self.assertIsNotNone(cmds)
        self.assertEqual((cmds[0].value, cmds[1].value), (0.0, 0.0))

    def test_confirm_frames_filters_single_frame_glitch(self):
        model, cfg = _make_config(confirm_frames=2, heartbeat_frames=10)
        adapter = BallTrackerAdapter(model, cfg)
        adapter.validate()
        adapter.initialize()

        blank = np.zeros((240, 320, 3), dtype=np.uint8)
        self.assertIsNone(adapter.on_observation(_obs(_frame_with_ball(270, 120))))
        self.assertIsNone(adapter.on_observation(_obs(blank)))

        self.assertIsNone(adapter.on_observation(_obs(_frame_with_ball(270, 120))))
        cmds = adapter.on_observation(_obs(_frame_with_ball(270, 120)))
        self.assertIsNotNone(cmds)
        self.assertEqual((cmds[0].value, cmds[1].value), (1.0, 0.0))

    def test_pans_and_tilts_until_ball_is_centered(self):
        model, cfg = _make_config(
            confirm_frames=1,
            deadzone_x=0.08,
            deadzone_y=0.08,
            min_move_frames=1,
            max_move_frames=2,
            settle_frames=1,
            heartbeat_frames=1,
        )
        adapter = BallTrackerAdapter(model, cfg)
        adapter.validate()
        adapter.initialize()

        ball_x, ball_y = 260.0, 50.0
        for _ in range(30):
            cmds = adapter.on_observation(
                _obs(_frame_with_ball(int(round(ball_x)), int(round(ball_y))))
            )
            if cmds is not None:
                ball_x -= cmds[0].value * 20.0
                ball_y += cmds[1].value * 16.0
                if (
                    abs((ball_x - 160.0) / 160.0) <= 0.08
                    and abs((120.0 - ball_y) / 120.0) <= 0.08
                ):
                    break

        self.assertLessEqual(abs((ball_x - 160.0) / 160.0), 0.08)
        self.assertLessEqual(abs((120.0 - ball_y) / 120.0), 0.08)

        centered = _frame_with_ball(int(round(ball_x)), int(round(ball_y)))
        last_cmds = None
        for _ in range(5):
            cmds = adapter.on_observation(_obs(centered))
            if cmds is not None:
                last_cmds = cmds
        self.assertEqual((last_cmds[0].value, last_cmds[1].value), (0.0, 0.0))

    def test_supports_axis_inversion(self):
        model, cfg = _make_config(
            confirm_frames=1, invert_pan=True, invert_tilt=True
        )
        adapter = BallTrackerAdapter(model, cfg)
        adapter.validate()
        adapter.initialize()

        cmds = adapter.on_observation(_obs(_frame_with_ball(270, 45)))
        self.assertIsNotNone(cmds)
        self.assertEqual((cmds[0].value, cmds[1].value), (-1.0, -1.0))

    def test_rejects_invalid_config(self):
        bad_cases = [
            {"blur_kernel_size": 4},
            {"hough_dp": 0.5},
            {"min_radius_fraction": 0.3, "max_radius_fraction": 0.2},
            {"confirm_frames": 0},
            {"min_move_frames": 5, "max_move_frames": 3},
        ]
        for kwargs in bad_cases:
            model, cfg = _make_config(**kwargs)
            adapter = BallTrackerAdapter(model, cfg)
            with self.assertRaises(ValueError):
                adapter.validate()


if __name__ == "__main__":
    unittest.main()
