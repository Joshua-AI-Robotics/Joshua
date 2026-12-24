import asyncio
import copy
import json
import math
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx2
from google.protobuf import json_format, text_format
from openai import AsyncOpenAI
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from config.proto.config_pb2 import Config
from demos.decisions_tracking.pan_tracking import PanTracking
from demos.decisions_tracking.replay.bag import bag_trace
from demos.decisions_tracking.replay.tracking_replay import TrackingReplay, run_demo
from ros2.utils.ros_python_paths import setup_import_paths

ZONES = (
    "far_left",
    "pan_left",
    "near_left",
    "near_right",
    "pan_right",
    "far_right",
    "hold",
    "stop",
)


class HeadReplayTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]

    def inputs(self, *, calibrated=False):
        config = text_format.Parse(
            (
                self.root
                / "demos/decisions_tracking/config/decisions_tracking_simulation.pbtxt"
            ).read_text(),
            Config(),
        )
        if calibrated:
            tracking = (
                config.ai.models.single_models[0]
                .openai_decisions_config.policy.questions[0]
                .tracking
            )
            tracking.horizontal_focal_length_widths = 1.0
            tracking.max_displacement_rad = 0.03
        trace = json.loads(
            (
                self.root / "demos/decisions_tracking/replay/tracking_trace.json"
            ).read_text()
        )
        return config, trace

    def test_tracking_reuses_only_a_matching_runtime_and_keeps_settings_private(self):
        config, trace = self.inputs()
        runtime = TrackingReplay(config, trace).runtime
        preset = copy.deepcopy(config)
        tracker = PanTracking(preset, trace, runtime=runtime)
        self.assertIs(tracker.runtime, runtime)
        self.assertIs(tracker.adapter, runtime.adapter)
        tracker.settings.min_confidence = 0.9
        self.assertEqual(
            runtime.adapter.settings,
            preset.ai.models.single_models[0].openai_decisions_config,
        )
        preset.ai.models.single_models[0].openai_decisions_config.deadline_ms += 1
        with self.assertRaisesRegex(ValueError, "does not match"):
            PanTracking(preset, trace, runtime=runtime)

    async def test_single_step_and_terminal_choices_invalidate_later_frames(self):
        for choice, once, reason in (
            ("pan_left", True, "single_step_finished"),
            ("hold", True, "single_step_finished"),
            ("finished", False, "goal_complete"),
            ("ask_operator", False, "clarification_required"),
        ):
            with self.subTest(choice=choice):
                config, trace = self.inputs()
                trace["events"] = trace["events"][:5]
                answer = trace["events"][3]["answer"]
                answer["choice"] = choice
                for item in answer["probabilities"]:
                    item["probability"] = float(item["value"] == choice)
                replay = TrackingReplay(config, trace)
                replay.set_goal(trace["goal"], single_step=once)
                first, later = await replay.run()
                self.assertEqual(first["decision"]["choice"], choice)
                self.assertEqual(first["command_rad"] is not None, choice == "pan_left")
                self.assertEqual(later["outcome"], "inactive")
                self.assertIsNone(replay.goal)
                self.assertEqual(replay.last_goal_outcome, reason)

    async def test_zone_is_absolute_and_limited_to_remaining_travel(self):
        far = math.atan(0.25)
        for choice, measured, latest, expected in (
            ("far_right", 0.1, 0.1, 0.1 + far),
            ("far_left", -0.1, -0.09, -0.1 - far),
            ("far_left", -0.4, -0.39, -0.5),
            ("far_right", 0.4, 0.39, 0.5),
            ("pan_right", 0.49, 0.49, 0.5),
            ("far_left", 0, 0.04, None),
        ):
            with self.subTest(measured=measured, latest=latest):
                config, trace = self.inputs(calibrated=True)
                trace["events"] = trace["events"][:4]
                initial, frame, feedback, reply = trace["events"]
                initial["packet"]["position"]["position"] = measured
                feedback["packet"]["position"]["position"] = latest
                answer = reply["answer"]
                answer["choice"] = choice
                answer["probabilities"] = [
                    {"value": label, "probability": float(label == choice)}
                    for label in ZONES
                ]
                (row,) = await TrackingReplay(config, trace).run()
                self.assertNotIn("frame_description", row)
                self.assertNotIn("measured_targets", row)
                if expected is None:
                    self.assertEqual(row["outcome"], "feedback_moved")
                    self.assertIsNone(row["command_rad"])
                else:
                    self.assertEqual(row["outcome"], "command")
                    self.assertAlmostEqual(row["command_rad"], expected)

    async def test_stale_tracking_feedback_cannot_finish_or_pause_a_goal(self):
        for label in ("finished", "ask_operator", "hold", "stop"):
            with self.subTest(label=label):
                config, trace = self.inputs(calibrated=True)
                trace["events"] = trace["events"][:4]
                trace["events"][0]["packet"]["position"]["position"] = 0.0
                trace["events"][2]["packet"]["position"]["position"] = 0.04
                answer = trace["events"][3]["answer"]
                answer["choice"] = label
                for item in answer["probabilities"]:
                    item["probability"] = float(item["value"] == label)
                if label == "stop":
                    answer["probabilities"] = [
                        {"value": name, "probability": float(name == label)}
                        for name in ZONES
                    ]
                replay = TrackingReplay(config, trace)
                if label != "stop":
                    replay.set_goal(trace["goal"], single_step=True)
                (row,) = await replay.run()
                self.assertEqual(row["outcome"], "feedback_moved")
                self.assertEqual(replay.goal, trace["goal"])
                self.assertIsNone(replay.last_goal_outcome)
                with self.assertRaisesRegex(ValueError, "input has ended"):
                    replay.set_goal("New goal")

    async def test_goal_origin_uses_the_first_valid_frame_and_encoder_pair(self):
        for angle, stamp, reason in (
            (0.8, 100_000_000, "invalid_measured_position"),
            (0.2, 70_000_000, "misaligned"),
            (0.2, 80_000_000, "expired"),
        ):
            with self.subTest(reason=reason):
                config, trace = self.inputs()
                trace["start_ns"] = stamp
                if reason == "expired":
                    settings = config.ai.models.single_models[0].openai_decisions_config
                    settings.max_receipt_age_ms = 20
                events = trace["events"]
                initial, frame = events[:2]
                valid, second, newer, reply, third, next_reply = events[5:11]
                initial["packet"]["position"]["position"] = angle
                initial["packet"]["sample_metadata"]["host_receipt_steady_ns"] = stamp
                valid["packet"]["position"]["position"] = 0.0
                trace["events"] = [
                    initial,
                    frame,
                    valid,
                    second,
                    newer,
                    dict(reply, request_sequence=2),
                    third,
                    dict(next_reply, request_sequence=3),
                ]
                replay = TrackingReplay(config, trace)
                respond = replay.respond
                contexts = []

                async def capture(request):
                    parts = json.loads(request.content)["input"][0]["content"]
                    contexts.append(parts[0]["data"])
                    return await respond(request)

                replay.respond = capture
                rejected, _, _ = await replay.run()
                self.assertEqual(rejected["outcome"], reason)
                first, later = contexts
                self.assertEqual(first["measured_position_rad"], 0.0)
                self.assertNotEqual(later["measured_position_rad"], 0.0)
                self.assertEqual(first["initial_position_rad"], 0.0)
                self.assertEqual(later["initial_position_rad"], 0.0)

    async def test_timed_playback_uses_provider_answer_and_newest_feedback(self):
        config, trace = self.inputs()
        settings = config.ai.models.single_models[0].openai_decisions_config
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
            answer = dict(scripted_reply["answer"], choice="pan_right")
            for entry in answer["probabilities"]:
                entry["probability"] = float(entry["value"] == "pan_right")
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
        self.assertEqual(row["decision"]["choice"], "pan_right")
        self.assertAlmostEqual(row["command_rad"], 0.29)

    async def test_live_replay_routes_framing_before_offering_frame_choices(self):
        for route, goal in (
            ("center_subject", "Keep the apple centered."),
            ("set_goal", "Keep the apple in the left third."),
        ):
            with self.subTest(route=route):
                config, trace = self.inputs(calibrated=True)
                trace["events"] = trace["events"][:2]
                settings = config.ai.models.single_models[0].openai_decisions_config
                settings.max_receipt_age_ms = settings.deadline_ms = 3000
                offered = {}

                async def handle(request):
                    (question,) = json.loads(request.content)["questions"]
                    name = question["name"]
                    labels = [c["value"] for c in question["choices"]]
                    offered[name] = labels
                    choice = route if name == "operator_intent" else "hold"
                    answer = dict(
                        type="choice",
                        name=name,
                        choice=choice,
                        confidence=1.0,
                        probabilities=[
                            dict(value=v, probability=float(v == choice))
                            for v in labels
                        ],
                    )
                    return httpx2.Response(
                        200, json={"model": settings.model, "answers": [answer]}
                    )

                client = AsyncOpenAI(
                    api_key="fixture",
                    http_client=httpx2.AsyncClient(
                        transport=httpx2.MockTransport(handle)
                    ),
                )
                with patch(
                    "demos.decisions_tracking.replay.tracking_replay.AsyncOpenAI",
                    return_value=client,
                ):
                    (row,) = await asyncio.wait_for(
                        run_demo(config, trace, True, goal), 5
                    )
                self.assertEqual(list(offered), ["operator_intent", "next_action"])
                self.assertEqual(
                    "far_left" in offered["next_action"], route == "center_subject"
                )
                self.assertEqual(
                    "fine_left" in offered["next_action"], route == "set_goal"
                )
                self.assertEqual(row["goal"], goal)
                self.assertEqual(row["outcome"], "no_command")

    async def test_reads_cdr_bag_and_uses_calibrated_nearby_feedback(self):
        setup_import_paths()
        import rosbag2_py
        from rclpy.serialization import serialize_message
        from std_msgs.msg import UInt8MultiArray

        config, fixture = self.inputs(calibrated=True)
        settings = config.ai.models.single_models[0].openai_decisions_config
        settings.deadline_ms = 3000
        settings.max_receipt_age_ms = 3500
        positions = [fixture["events"][i]["packet"] for i in (0, 2)]
        calibration = settings.policy.questions[0].tracking.calibration
        calibration.native_unit = "encoder_count"
        calibration.zero = 100
        calibration.radians_per_unit = 0.005
        for packet, count in zip(positions, (110, 112)):
            packet["sample_metadata"]["native_unit"] = calibration.native_unit
            packet["position"]["position"] = count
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
            swapped = copy.deepcopy(config)
            frame, position = swapped.ai.models.single_models[0].node.subscriptions
            frame.topic, position.topic = position.topic, frame.topic
            with self.assertRaisesRegex(
                ValueError, "Expected position on /tracking/frame, got image"
            ):
                async with bag_trace(swapped, path):
                    self.fail("Swapped topics were accepted")
            uncalibrated = copy.deepcopy(config)
            uncalibrated.ai.models.single_models[
                0
            ].openai_decisions_config.policy.questions[0].tracking.ClearField(
                "calibration"
            )
            with self.assertRaisesRegex(ValueError, "encoder_count.*on /tracking/pan"):
                async with bag_trace(uncalibrated, path):
                    self.fail("An uncalibrated encoder was accepted")
            async with bag_trace(config, path) as trace:
                tracker = TrackingReplay(config, trace)
                tracker.set_goal("red marker", capability="center_subject")

                async def handle(request):
                    while tracker.latest.id.sequence < 2:
                        await asyncio.sleep(0.001)
                    answer = fixture["events"][3]["answer"]
                    answer["probabilities"] = [
                        {
                            "value": option["value"],
                            "probability": float(option["value"] == answer["choice"]),
                        }
                        for option in json.loads(request.content)["questions"][0][
                            "choices"
                        ]
                    ]
                    return httpx2.Response(
                        200, json={"model": settings.model, "answers": [answer]}
                    )

                async with AsyncOpenAI(
                    api_key="test",
                    http_client=httpx2.AsyncClient(
                        transport=httpx2.MockTransport(handle)
                    ),
                ) as api:
                    (row,) = await asyncio.wait_for(tracker.run(api), 5)
        self.assertEqual(row["input_feedback"]["sequence"], 1)
        self.assertEqual(row["result_feedback"]["sequence"], 2)
        self.assertEqual(row["frame"]["receipt_ns"], 101_000_000)
        self.assertAlmostEqual(row["command_rad"], 0.05 - math.atan(0.11))

    async def test_scripted_target_matches_recorded_answers(self):
        config, trace = self.inputs()
        with self.assertRaisesRegex(ValueError, "goal recorded"):
            await run_demo(config, trace, False, "blue bottle")

    async def test_reader_exiting_mid_header_payload_fails_open(self):
        config, _ = self.inputs()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            helper = root / "demos/decisions_tracking/bag_reader"
            helper.parent.mkdir(parents=True)
            helper.write_text('#!/bin/sh\ncat "$1"\n')
            helper.chmod(0o755)
            partial = root / "partial"
            partial.write_bytes(struct.pack("!cI", b"H", 50) + b"{")
            with patch(
                "demos.decisions_tracking.replay.bag.repo_root", return_value=root
            ):
                with self.assertRaisesRegex(
                    ValueError, "Incomplete bag reader payload"
                ):
                    async with bag_trace(config, partial):
                        self.fail("Opened an incomplete stream")

    async def test_bad_frame_has_a_receipt_and_playback_continues(self):
        config, trace = self.inputs()
        trace["events"][6]["packet"]["image"]["data"] = ""
        rows = await run_demo(config, trace, False, trace["goal"])
        self.assertEqual(rows[2]["outcome"], "invalid_evidence")
        self.assertIsNone(rows[2]["command_rad"])
        self.assertEqual(len(rows), 16)
        self.assertEqual(rows[3]["outcome"], "command")

    async def test_record_becoming_due_after_evaluation_suppresses_the_command(self):
        config, trace = self.inputs()
        trace["events"] = trace["events"][:4]
        tracker = TrackingReplay(config, trace)
        record = tracker.record

        def record_with_due_feedback(event):
            if event.phase == "evaluated":
                tracker.next_event_ns = tracker.now()
            record(event)

        tracker.record = record_with_due_feedback
        (row,) = await tracker.run()
        self.assertEqual(row["outcome"], "replay_behind")
        self.assertIsNone(row["command_rad"])
        self.assertIsNone(row["result_feedback"])

    async def test_late_reader_withholds_command_until_feedback_is_current(self):
        config, trace = self.inputs()
        position, frame, newer, reply = trace["events"][:4]
        newer["at_ns"] = frame["at_ns"]
        newer["packet"]["sample_metadata"]["host_receipt_steady_ns"] = frame["at_ns"]
        newer["packet"]["position"]["position"] = 0.4
        second = copy.deepcopy(frame)
        second["packet"]["sample_metadata"]["sequence"] += 1

        async def slow_reader():
            yield position
            yield frame
            await tracker.changed.wait()
            yield newer
            yield second

        trace["events"] = slow_reader()
        tracker = TrackingReplay(config, trace)

        async def answer(request):
            offered = json.loads(request.content)["questions"][0]["choices"]
            answer = dict(
                reply["answer"],
                probabilities=[
                    {
                        "value": item["value"],
                        "probability": float(item["value"] == "pan_left"),
                    }
                    for item in offered
                ],
            )
            return httpx2.Response(
                200, json={"model": tracker.settings.model, "answers": [answer]}
            )

        async with AsyncOpenAI(
            api_key="test",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(answer)),
        ) as api:
            early, caught_up = await asyncio.wait_for(tracker.run(api), 3)
        self.assertEqual(early["outcome"], "replay_behind")
        self.assertIsNone(early["command_rad"])
        self.assertIsNone(early["result_feedback"])
        self.assertEqual(caught_up["result_feedback"]["sequence"], 2)
        self.assertAlmostEqual(caught_up["command_rad"], 0.3)

    async def test_discontinuity_rejects_old_pair_and_resumes_with_fresh_samples(self):
        config, trace = self.inputs()
        position, first, newer_position, reply = trace["events"][:4]
        gap = copy.deepcopy(first)
        after = copy.deepcopy(first)
        for seq, event, at in ((2, gap, 105000000), (3, after, 110000000)):
            event["at_ns"] = at
            event["packet"]["sample_metadata"].update(
                sequence=seq, host_receipt_steady_ns=at, discontinuity=seq == 2
            )
        late_cached = dict(position, at_ns=106000000)
        trace["events"] = [
            position,
            first,
            gap,
            late_cached,
            newer_position,
            after,
            reply,
            dict(reply, request_sequence=3),
        ]
        stale, unpaired, fresh = await TrackingReplay(config, trace).run()
        self.assertEqual(stale["outcome"], "inactive")
        self.assertEqual(unpaired["outcome"], "missing_measured_position")
        self.assertIsNone(unpaired["input_feedback"])
        self.assertEqual(fresh["input_feedback"]["sequence"], 2)
        self.assertAlmostEqual(fresh["command_rad"], 0.09)

    async def test_first_camera_discontinuity_requires_fresh_feedback(self):
        config, trace = self.inputs()
        position, frame, newer, reply = trace["events"][:4]
        frame["packet"]["sample_metadata"]["discontinuity"] = True
        after = copy.deepcopy(frame)
        after["at_ns"] = newer["at_ns"] + 1
        after["packet"]["sample_metadata"].update(
            sequence=2, discontinuity=False, host_receipt_steady_ns=after["at_ns"]
        )
        trace["events"] = [
            position,
            frame,
            newer,
            after,
            dict(reply, request_sequence=2),
        ]
        unpaired, fresh = await TrackingReplay(config, trace).run()
        self.assertIsNone(unpaired["command_rad"])
        self.assertIsNone(unpaired["input_feedback"])
        self.assertEqual(fresh["outcome"], "command")

    async def test_cached_encoder_at_discontinuity_cannot_reestablish_feedback(self):
        config, trace = self.inputs()
        position, gap, fresh, reply = trace["events"][:4]
        stamp = position["at_ns"]
        gap["at_ns"] = stamp
        gap["packet"]["sample_metadata"].update(
            host_receipt_steady_ns=stamp, discontinuity=True
        )
        after = copy.deepcopy(gap)
        after["at_ns"] = stamp + 2
        after["packet"]["sample_metadata"].update(
            sequence=2, discontinuity=False, host_receipt_steady_ns=stamp + 2
        )
        final = copy.deepcopy(after)
        final["at_ns"] = fresh["at_ns"] + 1
        final["packet"]["sample_metadata"].update(
            sequence=3, host_receipt_steady_ns=final["at_ns"]
        )
        trace["events"] = [
            position,
            gap,
            dict(position, at_ns=stamp + 1),
            after,
            fresh,
            final,
            dict(reply, request_sequence=3),
        ]
        _, unpaired, recovered = await TrackingReplay(config, trace).run()
        self.assertIsNone(unpaired["input_feedback"])
        self.assertEqual(unpaired["outcome"], "missing_measured_position")
        self.assertEqual(recovered["outcome"], "command")

    async def test_explicit_zero_identity_and_receipt_survive_wire_round_trip(self):
        config, trace = self.inputs()
        position, frame, _, reply = trace["events"][:4]
        trace.update(start_ns=0, events=[position, frame, reply])
        for event in (position, frame):
            event["at_ns"] = 0
            meta = event["packet"]["sample_metadata"]
            meta.update(sequence=0, host_receipt_steady_ns=0)
            packet = json_format.ParseDict(event["packet"], PerceptionPacket())
            event["packet"] = PerceptionPacket.FromString(packet.SerializeToString())
        reply["at_ns"] = 1
        (row,) = await TrackingReplay(config, trace).run()
        self.assertEqual(row["outcome"], "command")
        for event in (position, frame):
            for field in ("sequence", "host_receipt_steady_ns"):
                with self.subTest(kind=event["kind"], field=field):
                    event["packet"].sample_metadata.ClearField(field)
                    with self.assertRaisesRegex(
                        ValueError, "Invalid sample identity or timestamp"
                    ):
                        await TrackingReplay(config, trace).run()
                    setattr(event["packet"].sample_metadata, field, 0)

    async def test_unknown_clock_sentinel_cannot_align_recordings(self):
        config, trace = self.inputs()
        trace["host_clock_id"] = "unavailable"
        for event in trace["events"]:
            if "packet" in event:
                event["packet"]["sample_metadata"]["host_clock_id"] = "unavailable"
        with self.assertRaisesRegex(ValueError, "known host receipt clock"):
            await TrackingReplay(config, trace).run()

    async def test_cancelling_blocked_bag_open_reaps_reader(self):
        config, _ = self.inputs()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            helper = root / "demos/decisions_tracking/bag_reader"
            helper.parent.mkdir(parents=True)
            pidfile = root / "pid"
            helper.write_text("#!/bin/sh\n" 'echo "$$" > "$1"\n' "exec sleep 60\n")
            helper.chmod(0o755)

            async def read():
                async with bag_trace(config, pidfile):
                    self.fail("Blocked reader unexpectedly returned a trace")

            with patch(
                "demos.decisions_tracking.replay.bag.repo_root", return_value=root
            ):
                task = asyncio.create_task(read())
                try:

                    async def started():
                        while not pidfile.exists() or not pidfile.read_text().strip():
                            await asyncio.sleep(0.005)

                    await asyncio.wait_for(started(), 3)
                finally:
                    task.cancel()
                    await asyncio.wait_for(
                        asyncio.gather(task, return_exceptions=True), 3
                    )
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pidfile.read_text()), 0)

    async def test_unrelated_receipt_clocks_fail_before_classification(self):
        config, trace = self.inputs()
        trace["events"][1]["packet"]["sample_metadata"]["host_clock_id"] = "other-boot"
        with self.assertRaisesRegex(ValueError, "clock"):
            await TrackingReplay(config, trace).run()

    async def test_explicit_displacement_limit_still_rejects_motion(self):
        for limit in (0.0, 0.03):
            with self.subTest(limit=limit):
                config, trace = self.inputs()
                policy = config.ai.models.single_models[
                    0
                ].openai_decisions_config.policy
                policy.questions[0].tracking.max_displacement_rad = limit
                trace["events"] = trace["events"][:4]
                trace["events"][2]["packet"]["position"]["position"] = 0.16
                (row,) = await TrackingReplay(config, trace).run()
                self.assertEqual(row["outcome"], "feedback_moved")
                self.assertIsNone(row["command_rad"])

    def test_bag_requires_the_recording_preset(self):
        result = subprocess.run(
            [
                self.root / "demos/decisions_tracking/head_replay",
                "--bag",
                "recording",
                "--live-decisions",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("--bag requires --preset", result.stderr)

    def test_camera_preset_through_sdk_and_local_policy(self):
        tool = self.root / "demos/decisions_tracking/head_replay"
        rows = [
            json.loads(line)
            for line in subprocess.check_output([tool], text=True).splitlines()
        ]
        self.assertEqual(
            [row["outcome"] for row in rows],
            [
                "command",
                "duplicate",
                "command",
                "command",
                "no_command",
                "no_command",
                "no_command",
                "misaligned",
                "malformed_response",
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
        self.assertEqual(rows[2]["decision"]["choice"], "pan_left")
        self.assertNotEqual(
            rows[2]["input_feedback"]["sequence"],
            rows[2]["result_feedback"]["sequence"],
        )
        self.assertAlmostEqual(rows[2]["command_rad"], -0.12)
        self.assertAlmostEqual(rows[3]["command_rad"], 0.08)
        self.assertAlmostEqual(rows[11]["command_rad"], 0.4)
        for row in rows:
            self.assertEqual(
                row["command_rad"] is not None, row["outcome"] == "command"
            )


if __name__ == "__main__":
    unittest.main()
