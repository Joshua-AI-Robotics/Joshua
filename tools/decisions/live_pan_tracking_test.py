import asyncio
import base64
import io
import json
import unittest
from unittest.mock import Mock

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

    def test_resolves_exactly_one_configured_actuator_by_joint_name(self):
        actions = self.config.robot.actions.single_actions
        actions[0].actuator.actuator_name = "tilt"
        with self.assertRaisesRegex(ValueError, "one actuator"):
            LivePanTracking(self.config, self.trace)
        pan = actions.add().actuator
        pan.actuator_name = "pan"
        pan.operational_upper_limit = 2100
        tracker = LivePanTracking(self.config, self.trace)
        self.assertEqual(tracker.actuator.operational_upper_limit, 2100)
        actions.add().actuator.CopyFrom(pan)
        with self.assertRaisesRegex(ValueError, "one actuator"):
            LivePanTracking(self.config, self.trace)

    async def test_detect_without_reference_then_verify_only_pan_proposals(self):
        config, trace = self.config, self.trace
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = settings.max_receipt_age_ms = 1000
        tracker = LivePanTracking(config, trace)
        tracker.now = lambda: tracker.clock.now
        tracker.set_target("green apple")
        position, frame = [
            json_format.ParseDict(event["packet"], PerceptionPacket())
            for event in trace["events"][:2]
        ]
        position.position.position = 0
        locate = Mock(return_value=())

        def feedback():
            return tracker.latest

        decisions = []
        calls = []
        choices = [
            "target_centered",
            "target_absent",
            "uncertain",
            "target_left",
            "target_right",
        ]
        ticks = []

        async def answer(request):
            content = json.loads(request.content)["input"][0]["content"]
            image = next(
                part["image_url"] for part in content if part["type"] == "input_image"
            )
            with Image.open(
                io.BytesIO(base64.b64decode(image.split(",")[1]))
            ) as decoded:
                calls.append(decoded.convert("RGB").tobytes())
            choice = choices[len(calls) - 1]
            result = dict(trace["events"][3]["answer"], choice=choice)
            for item in result["probabilities"]:
                item["probability"] = float(item["value"] == choice)
            return httpx2.Response(
                200, json={"model": tracker.settings.model, "answers": [result]}
            )

        def sink(result):
            decisions.append(result)
            tracker.rows[result.request_id.sequence][
                "command_rad"
            ] = result.outcome.position
            ticks.append(tracker.pan_tick(result, locate, feedback))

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
                sources={"frame": ("camera-A", 0), "target": ("operator", 0)},
                feedback=("encoder-A", 0),
            )
            images = []
            for index, x in enumerate((2, None, None, None, 4)):
                stamp = trace["start_ns"] + index * 500_000_000
                tracker.clock.advance(stamp)
                for packet in (frame, position):
                    packet.sample_metadata.host_receipt_steady_ns = stamp
                    packet.sample_metadata.sequence = index + 1
                tracker.position(position)
                pixels = bytearray(15)
                if x is not None:
                    pixels[x * 3 + 1] = 255
                frame.image.data = bytes(pixels)
                images.append(bytes(pixels))
                if index == 4:
                    locate.return_value = (0.9,)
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
                if index < 3:
                    locate.assert_not_called()
            self.assertEqual(calls, images)
            self.assertEqual(ticks, [None, 2113])
            self.assertEqual(
                [call.args[0] for call in locate.call_args_list], ["green apple"] * 2
            )
            tracker.set_target(None)
            self.assertIsNone(tracker.pan_tick(decisions[-1], locate, feedback))
            tracker.set_target("blue mug")
            frame.sample_metadata.sequence += 1
            self.assertTrue(tracker.sample_frame(session, generation, frame))
            session.stop()


if __name__ == "__main__":
    unittest.main()
