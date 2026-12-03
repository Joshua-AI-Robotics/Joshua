import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import httpx2
from google.protobuf import json_format, text_format
from openai import AsyncOpenAI
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from config.proto.config_pb2 import Config
from ros2.utils.ros_python_paths import setup_import_paths
from tools.decisions.bag import bag_trace
from tools.decisions.head_replay import TrackingReplay, run_demo


class HeadReplayTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]

    def inputs(self):
        config = text_format.Parse(
            (
                self.root
                / "config/config_preset/example/decisions_tracking_replay.pbtxt"
            ).read_text(),
            Config(),
        )
        trace = json.loads((self.root / "tools/decisions/head_trace.json").read_text())
        return config, trace

    async def test_timed_playback_uses_provider_answer_and_newest_feedback(self):
        config, trace = self.inputs()
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = 3000
        settings.max_receipt_age_ms = 3500
        first_position, frame, newer_position, scripted_reply = trace["events"][:4]
        trace["events"] = [first_position, frame, newer_position, scripted_reply]
        tracker = TrackingReplay(config, trace)
        calls = []

        async def handle(request):
            calls.append(json.loads(request.content))
            while tracker.latest.id.sequence == 1:
                await asyncio.sleep(0.001)
            answer = dict(scripted_reply["answer"], choice="target_right")
            for entry in answer["probabilities"]:
                entry["probability"] = float(entry["value"] == "target_right")
            return httpx2.Response(
                200, json={"model": settings.model, "answers": [answer]}
            )

        async with AsyncOpenAI(
            api_key="test",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
        ) as client:
            (row,) = await asyncio.wait_for(tracker.run(client), 5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(row["provider"], "live")
        self.assertEqual(row["decision"]["choice"], "target_right")
        self.assertAlmostEqual(row["command_rad"], 0.29)

    async def test_reads_cdr_bag_and_uses_calibrated_nearby_feedback(self):
        setup_import_paths()
        import rosbag2_py
        from rclpy.serialization import serialize_message
        from std_msgs.msg import UInt8MultiArray

        config, fixture = self.inputs()
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = 3000
        settings.max_receipt_age_ms = 3500
        positions = [fixture["events"][i]["packet"] for i in (0, 2)]
        for packet, ticks in zip(positions, (2048, 2050)):
            packet["sample_metadata"]["native_unit"] = "sts3215_tick"
            packet["position"]["position"] = ticks
        samples = [
            ("/tracking/pan", positions[0]),
            ("/tracking/frame", fixture["events"][1]["packet"]),
            ("/tracking/pan", positions[1]),
            ("/tracking/pan", positions[1]),
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tracking"
            writer = rosbag2_py.SequentialWriter()
            writer.open(
                rosbag2_py.StorageOptions(uri=str(path), storage_id="sqlite3"),
                rosbag2_py.ConverterOptions("", ""),
            )
            for index, topic in enumerate(("/tracking/frame", "/tracking/pan")):
                args = dict(
                    name=topic,
                    type="std_msgs/msg/UInt8MultiArray",
                    serialization_format="cdr",
                )
                try:
                    metadata = rosbag2_py.TopicMetadata(**args)
                except TypeError:
                    metadata = rosbag2_py.TopicMetadata(**{**args, "id": index})
                writer.create_topic(metadata)
            for number, (topic, sample) in enumerate(samples):
                packet = json_format.ParseDict(sample, PerceptionPacket())
                msg = UInt8MultiArray(data=packet.SerializeToString())
                writer.write(topic, serialize_message(msg), 1_000_000_000 + number)
            del writer
            tracker = TrackingReplay(config, bag_trace(config, path))
            tracker.set_target("red marker")

            async def handle(request):
                while tracker.latest.id.sequence < 2:
                    await asyncio.sleep(0.001)
                return httpx2.Response(
                    200,
                    json={
                        "model": settings.model,
                        "answers": [fixture["events"][3]["answer"]],
                    },
                )

            async with AsyncOpenAI(
                api_key="test",
                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
            ) as api:
                (row,) = await asyncio.wait_for(tracker.run(api), 5)
        self.assertEqual(row["input_feedback"]["sequence"], 1)
        self.assertEqual(row["result_feedback"]["sequence"], 2)
        self.assertEqual(row["frame"]["receipt_ns"], 101_000_000)
        self.assertAlmostEqual(row["command_rad"], 2 * 0.0015339807878856412 - 0.1)

    async def test_scripted_target_matches_recorded_answers(self):
        config, trace = self.inputs()
        with self.assertRaisesRegex(ValueError, "target recorded"):
            await run_demo(config, trace, False, "blue bottle")

    async def test_bad_frame_has_a_receipt_and_playback_continues(self):
        config, trace = self.inputs()
        trace["events"][6]["packet"]["image"]["data"] = ""
        rows = await run_demo(config, trace, False, trace["target"])
        self.assertEqual(rows[2]["outcome"], "invalid_evidence")
        self.assertIsNone(rows[2]["command_rad"])
        self.assertEqual(len(rows), 16)
        self.assertEqual(rows[3]["outcome"], "command")

    async def test_unrelated_receipt_clocks_fail_before_classification(self):
        config, trace = self.inputs()
        trace["events"][1]["packet"]["sample_metadata"]["host_clock_id"] = "other-boot"
        with self.assertRaisesRegex(ValueError, "clock"):
            await TrackingReplay(config, trace).run()

    def test_camera_preset_through_sdk_and_local_policy(self):
        tool = self.root / "tools/decisions/head_replay"
        rows = [
            json.loads(line)
            for line in subprocess.check_output([tool], text=True).splitlines()
        ]
        self.assertEqual(
            [row["outcome"] for row in rows],
            [
                "command",
                "duplicate",
                "feedback_moved",
                "command",
                "no_command",
                "no_command",
                "no_command",
                "misaligned",
                "target_out_of_bounds",
                "low_confidence",
                "superseded",
                "command",
                "refused",
                "provider_failed",
                "expired",
                "inactive",
            ],
        )
        self.assertAlmostEqual(rows[0]["input_feedback"]["position_rad"], 0.2)
        self.assertAlmostEqual(rows[0]["result_feedback"]["position_rad"], 0.19)
        self.assertAlmostEqual(rows[0]["command_rad"], 0.09)
        self.assertAlmostEqual(rows[0]["next_measured_feedback"]["position_rad"], 0.09)
        self.assertEqual(rows[0]["frame"], rows[1]["frame"])
        self.assertEqual(rows[0]["frame"]["receipt_ns"], 101_000_000)
        self.assertEqual(rows[0]["frame"]["sequence"], 1)
        self.assertEqual(rows[2]["decision"]["choice"], "target_left")
        self.assertNotEqual(
            rows[2]["input_feedback"]["sequence"],
            rows[2]["result_feedback"]["sequence"],
        )
        self.assertAlmostEqual(rows[3]["command_rad"], 0.08)
        self.assertAlmostEqual(rows[11]["command_rad"], 0.4)
        for row in rows:
            self.assertEqual(
                row["command_rad"] is not None, row["outcome"] == "command"
            )


if __name__ == "__main__":
    unittest.main()
