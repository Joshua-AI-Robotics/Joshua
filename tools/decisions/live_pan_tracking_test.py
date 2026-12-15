import asyncio
import base64
import io
import json
import unittest

import httpx2
from google.protobuf import json_format, text_format
from openai import AsyncOpenAI
from PIL import Image
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.manifest import repo_root
from config.proto.config_pb2 import Config
from tools.decisions.live_pan_tracking import LivePanTracking


class LivePanTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = repo_root()
        self.config = text_format.Parse(
            (
                root / "config/config_preset/example/decisions_tracking_hardware.pbtxt"
            ).read_text(),
            Config(),
        )
        self.trace = json.loads(
            (root / "tools/decisions/tracking_trace.json").read_text()
        )

    def test_hardware_matches_simulation_policy_except_physical_calibration_and_guard(
        self,
    ):
        simulation = text_format.Parse(
            (
                repo_root()
                / "config/config_preset/example/decisions_tracking_simulation.pbtxt"
            ).read_text(),
            Config(),
        )
        tracker = LivePanTracking(self.config, self.trace)
        tracking = tracker.question.tracking
        self.assertAlmostEqual(tracking.max_displacement_rad, 0.03)
        self.assertEqual(tracking.calibration.native_unit, "sts3215_tick")
        self.assertAlmostEqual(tracking.horizontal_focal_length_widths, 1.08)
        full_ticks = (
            max(c.position_delta for c in tracker.question.choices)
            / tracking.calibration.radians_per_unit
        )
        self.assertAlmostEqual(
            full_ticks / tracker.actuator.sts3215_config.move_speed,
            tracker.sample_period_ns / 2e9,
            delta=0.002,
        )
        for field in (
            "max_displacement_rad",
            "calibration",
            "horizontal_focal_length_widths",
        ):
            tracking.ClearField(field)
        self.assertEqual(self.config.ai, simulation.ai)

    def test_calibrated_centerline_and_uncalibrated_fallback(self):
        tracker = LivePanTracking(self.config, self.trace)
        for offset, action in (
            (-70, "pan_left"),
            (-35, "half_left"),
            (-17, "fine_left"),
            (0, "hold"),
            (17, "fine_right"),
            (35, "half_right"),
            (70, "pan_right"),
        ):
            with self.subTest(offset=offset):
                image = Image.new("RGB", (640, 480))
                center = 320 + offset
                image.paste("blue", (center - 60, 100, center + 60, 380))
                image.paste("blue", (center + 60, 210, center + 100, 270))
                self.assertIn(f'"blue": "{action}"', tracker.describe_frame(image))
        tracker.question.tracking.ClearField("horizontal_focal_length_widths")
        legacy = LivePanTracking(self.config, self.trace)
        self.assertIn("blue pixels average", legacy.describe_frame(image))

    def test_resolves_exactly_one_configured_actuator_by_joint_name(self):
        actions = self.config.robot.actions.single_actions
        actions[0].actuator.actuator_name = "tilt"
        with self.assertRaisesRegex(ValueError, "one actuator"):
            LivePanTracking(self.config, self.trace)
        pan = actions.add().actuator
        pan.CopyFrom(actions[0].actuator)
        pan.actuator_name = "pan"
        pan.operational_upper_limit = 2100
        tracker = LivePanTracking(self.config, self.trace)
        self.assertEqual(tracker.actuator.operational_upper_limit, 2100)
        actions.add().actuator.CopyFrom(pan)
        with self.assertRaisesRegex(ValueError, "one actuator"):
            LivePanTracking(self.config, self.trace)

    async def test_only_fresh_goal_steps_reach_the_servo(self):
        config, trace = self.config, self.trace
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = settings.max_receipt_age_ms = 1000
        tracker = LivePanTracking(config, trace)
        tracker.now = lambda: tracker.clock.now
        tracker.set_goal("Keep the green apple on the left edge.")
        position, frame = [
            json_format.ParseDict(event["packet"], PerceptionPacket())
            for event in trace["events"][:2]
        ]
        position.position.position = 0

        def feedback():
            return tracker.latest

        decisions = []
        calls = []
        choices = [
            "hold",
            "hold",
            "hold",
            "pan_left",
            "pan_left",
            "pan_right",
            "pan_right",
            "hold",
            "fine_left",
            "half_right",
        ]
        ticks = []

        async def answer(request):
            body = json.loads(request.content)
            content = body["input"][0]["content"]
            capabilities = content[0]["data"]
            self.assertEqual(
                content[1]["text"], "Operator instruction: " + tracker.goal
            )
            options = {
                c["value"]: c["description"] for c in body["questions"][0]["choices"]
            }
            self.assertEqual(
                options["pan_left"], tracker.question.choices[0].description
            )
            if len(calls) == 4:
                self.assertNotIn("pan_right", capabilities["actions"])
                self.assertNotIn(
                    "pan_right", [c["value"] for c in body["questions"][0]["choices"]]
                )
            image = next(
                part["image_url"] for part in content if part["type"] == "input_image"
            )
            with Image.open(
                io.BytesIO(base64.b64decode(image.split(",")[1]))
            ) as decoded:
                calls.append(decoded.convert("RGB").tobytes())
            summary = content[-1]["text"]
            if len(calls) in (1, 5):
                self.assertIn('"green": "hold"', summary)
            else:
                self.assertNotIn('"green"', summary)
            choice = choices[len(calls) - 1]
            result = dict(trace["events"][3]["answer"], choice=choice)
            result["probabilities"] = [
                {"value": label, "probability": float(label == choice)}
                for label in capabilities["actions"]
            ]
            return httpx2.Response(
                200, json={"model": tracker.settings.model, "answers": [result]}
            )

        def sink(result):
            decisions.append(result)
            tracker.rows[result.request_id.sequence][
                "command_rad"
            ] = result.outcome.position
            if result.request_id.sequence == 6:
                upper = tracker.actuator.operational_upper_limit
                tracker.actuator.operational_upper_limit = 2100
                self.assertIsNone(tracker.pan_tick(result, feedback))
                tracker.actuator.operational_upper_limit = upper
            tick = tracker.pan_tick(result, feedback)
            self.assertEqual(tracker.pan_tick(result, feedback), tick)
            ticks.append(tick)

        async with AsyncOpenAI(
            api_key="fixture",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(answer)),
        ) as api, tracker.adapter.session(
            run=trace["run"],
            config_id=tracker.config_id,
            client=api,
            latest_feedback=feedback,
            record=tracker.record,
            sink=sink,
            clock=tracker.now,
            schedule_at=tracker.clock.schedule,
        ) as session:
            tracker.session = session
            generation = session.start(
                trigger="frame",
                sources={"frame": ("camera-A", 0), "goal": ("operator", 0)},
                feedback=("encoder-A", 0),
            )
            images = []
            for index, x in enumerate(
                (2, None, None, None, 4, None, None, None, None, None)
            ):
                stamp = trace["start_ns"] + index * 500_000_000
                tracker.clock.advance(stamp)
                for packet in (frame, position):
                    packet.sample_metadata.host_receipt_steady_ns = stamp
                    packet.sample_metadata.sequence = index + 1
                position.position.position = 0.1 if index == 4 else 0.0
                tracker.position(position)
                pixels = bytearray(15)
                if x is not None:
                    pixels[x * 3 + 1] = 255
                frame.image.data = bytes(pixels)
                images.append(bytes(pixels))
                self.assertTrue(tracker.sample_frame(session, generation, frame))
                self.assertFalse(tracker.sample_frame(session, generation, frame))
                if index == 0:
                    tracker.clock.advance(stamp + 500_000_000)
                    self.assertFalse(tracker.sample_frame(session, generation, frame))
                while tracker.pending:
                    tracker.changed.clear()
                    await asyncio.wait_for(tracker.changed.wait(), 2)
                if index:
                    self.assertFalse(tracker.sample_frame(session, generation, frame))
            self.assertEqual(calls, images)
            self.assertEqual(ticks, [1983, 2048, 2081, 2113, 2032, 2064])
            self.assertIsNone(tracker.pan_tick(decisions[-1], feedback))
            tracker.set_goal(None)
            tracker.set_goal("blue mug")
            frame.sample_metadata.sequence += 1
            self.assertTrue(tracker.sample_frame(session, generation, frame))
            session.stop()


if __name__ == "__main__":
    unittest.main()
