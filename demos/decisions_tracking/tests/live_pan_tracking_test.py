import asyncio
import base64
import copy
import io
import json
import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import httpx2
from google.protobuf import json_format, text_format
from openai import AsyncOpenAI
from PIL import Image
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.manifest import repo_root
from config.proto.config_pb2 import Config
from demos.decisions_tracking.hardware.live_pan_tracking import (
    LivePanBridge,
    LivePanTracking,
)
from demos.decisions_tracking.pan_tracking import load_tracking_config
from demos.decisions_tracking.replay.tracking_replay import ReplayClock


class LivePanTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = repo_root()
        self.config = text_format.Parse(
            (
                root
                / "demos/decisions_tracking/config/decisions_tracking_hardware.pbtxt"
            ).read_text(),
            Config(),
        )
        self.trace = json.loads(
            (root / "demos/decisions_tracking/replay/tracking_trace.json").read_text()
        )

    def test_both_presets_pass_shared_validation(self):
        presets = repo_root() / "demos/decisions_tracking/config"
        for mode in ("hardware", "simulation"):
            with self.subTest(mode=mode):
                load_tracking_config(presets / f"decisions_tracking_{mode}.pbtxt")

    def test_hardware_matches_simulation_except_device_settings(self):
        simulation = text_format.Parse(
            (
                repo_root()
                / "demos/decisions_tracking/config/decisions_tracking_simulation.pbtxt"
            ).read_text(),
            Config(),
        )
        tracker = LivePanTracking(self.config, self.trace)
        tracking = tracker.question.tracking
        self.assertAlmostEqual(tracking.max_displacement_rad, 0.03)
        self.assertEqual(tracking.calibration.native_unit, "sts3215_tick")
        self.assertAlmostEqual(tracking.horizontal_focal_length_widths, 1.08)
        (joint,) = tracker.settings.policy.requirements.joints
        cal = tracking.calibration
        self.assertEqual(tracker.actuator.operational_lower_limit, 655)
        self.assertEqual(tracker.actuator.operational_upper_limit, 3269)
        self.assertLessEqual(joint.minimum, tracker.action_range_rad[0])
        self.assertGreaterEqual(joint.maximum, tracker.action_range_rad[1])
        full_ticks = (
            max(c.position_delta for c in tracker.question.choices)
            / cal.radians_per_unit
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
        self.assertEqual(tracker.settings.jpeg_quality, 90)
        tracker.settings.ClearField("jpeg_quality")
        sim_settings = simulation.ai.models.single_models[0].openai_decisions_config
        (sim_joint,) = sim_settings.policy.requirements.joints
        joint.minimum, joint.maximum = sim_joint.minimum, sim_joint.maximum
        self.assertEqual(self.config.ai, simulation.ai)

    def test_injected_runtime_must_match_policy_and_actuator_configuration(self):
        other = copy.deepcopy(self.config)
        settings = other.ai.models.single_models[0].openai_decisions_config
        calibration = settings.policy.questions[0].tracking.calibration
        calibration.radians_per_unit *= -1
        motor = Mock()
        with self.assertRaisesRegex(ValueError, "does not match"):
            LivePanBridge(
                self.config,
                self.trace,
                motor,
                runtime=LivePanTracking(other, self.trace).runtime,
            )
        calibration.radians_per_unit *= -1
        other.robot.actions.single_actions[0].actuator.operational_upper_limit -= 1
        with self.assertRaisesRegex(ValueError, "does not match"):
            LivePanBridge(
                self.config,
                self.trace,
                motor,
                runtime=LivePanTracking(other, self.trace).runtime,
            )
        motor.enable.assert_not_called()
        motor.publish.assert_not_called()

    def test_camera_calibration_applies_only_to_ongoing_tracking(self):
        tracker = LivePanTracking(self.config, self.trace)
        tracker.set_goal("Track any mug.", capability="center_subject")
        self.assertTrue(tracker.directional)
        revision = tracker.goal_revision
        tracker.set_goal("Track any mug.")
        self.assertFalse(tracker.directional)
        self.assertGreater(tracker.goal_revision, revision)
        tracker.set_goal("Pan once.", single_step=True)
        self.assertFalse(tracker.directional)

    async def test_feedback_and_shutdown_in_same_turn_preserve_cancellation(self):
        tracker = LivePanBridge(self.config, self.trace, Mock())
        task = asyncio.create_task(tracker._wait_for_feedback(500_000_000))
        await asyncio.sleep(0)
        tracker._feedback.set()
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_goal_origin_uses_first_in_range_reading(self):
        for capability in ("center_subject", "set_goal"):
            with self.subTest(capability=capability):
                tracker = LivePanTracking(self.config, self.trace)
                tracker.set_goal("Track the mug", capability=capability)
                clock = ReplayClock()
                clock.advance(self.trace["start_ns"])
                tracker.now = lambda: clock.now
                position, frame = [
                    json_format.ParseDict(event["packet"], PerceptionPacket())
                    for event in self.trace["events"][:2]
                ]
                position.sample_metadata.native_unit = "sts3215_tick"
                origins = []

                async def answer(request):
                    body = json.loads(request.content)
                    data = body["input"][0]["content"][0]["data"]
                    origins.append(data["initial_position_rad"])
                    refusal = dict(name=body["questions"][0]["name"], type="refusal")
                    return httpx2.Response(
                        200,
                        json={"model": tracker.settings.model, "answers": [refusal]},
                    )

                async with AsyncOpenAI(
                    api_key="fixture",
                    http_client=httpx2.AsyncClient(
                        transport=httpx2.MockTransport(answer)
                    ),
                ) as api, tracker.open_policy(
                    api, schedule_at=clock.schedule
                ) as session:
                    for seq, tick in enumerate((3270, 3260), 1):
                        clock.advance(clock.now + tracker.sample_period_ns)
                        for packet in (position, frame):
                            packet.sample_metadata.sequence = seq
                            packet.sample_metadata.host_receipt_steady_ns = clock.now
                        position.position.position = tick
                        tracker.position(position)
                        tracker.changed.clear()
                        self.assertTrue(
                            tracker.sample_frame(session, tracker.generation, frame)
                        )
                        await asyncio.wait_for(tracker.changed.wait(), 2)
                self.assertEqual(
                    tracker.rows[1]["outcome"], "invalid_measured_position"
                )
                cal = tracker.question.tracking.calibration
                self.assertEqual(len(origins), 1)
                self.assertAlmostEqual(
                    origins[0], (3260 - cal.zero) * cal.radians_per_unit
                )

    async def test_idle_release_and_motion_deadlines_are_bounded(self):
        for case in ("idle", "stalled", "hold", "gap", "stale"):
            with self.subTest(case=case):
                tracker = LivePanBridge(self.config, self.trace, Mock())
                clock = ReplayClock()
                tracker.now = lambda: clock.now
                position = json_format.ParseDict(
                    self.trace["events"][0]["packet"], PerceptionPacket()
                )
                start = self.trace["start_ns"]
                clock.advance(start)
                position.position.position = 0
                tracker.position(position)
                row = dict(
                    goal_revision=tracker.goal_revision,
                    sent_ns=start,
                    motor_status="moving",
                    from_ticks=2048,
                    published_tick=1983,
                )
                task = asyncio.create_task(tracker._track(row, tracker.segment))
                await asyncio.sleep(0)
                for n in range(1, 5):
                    clock.advance(start + n * 310_000_000)
                    if case == "idle":
                        position.position.position = -0.1
                    if case == "hold":
                        tracker._hold = True
                    if case == "gap":
                        position.sample_metadata.discontinuity = True
                    position.sample_metadata.sequence += 1
                    if case != "stale":
                        position.sample_metadata.host_receipt_steady_ns = clock.now
                    tracker.position(position)
                    while not task.done() and tracker._feedback.is_set():
                        await asyncio.sleep(0)
                    if task.done():
                        break
                if case in ("stale", "stalled"):
                    with self.assertRaises((RuntimeError, TimeoutError)):
                        await task
                    self.assertEqual(row["motor_status"], "failed")
                else:
                    await asyncio.wait_for(task, 0.25)
                    self.assertEqual(
                        row["motor_status"],
                        "reached" if case == "idle" else "cancelled",
                    )
                if case == "idle":
                    self.assertLess(clock.now - start, 1_500_000_000)
                    tracker.motor.publish.assert_not_called()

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

    def test_nearest_feedback_without_rewinding_or_spending_a_sample_slot(self):
        tracker = LivePanTracking(self.config, self.trace)
        position, frame = [
            json_format.ParseDict(event["packet"], PerceptionPacket())
            for event in self.trace["events"][:2]
        ]
        tracker.now = lambda: self.trace["start_ns"] + 180_000_000
        position.position.position = 0.0
        tracker.position(position)
        session = Mock()
        frame.sample_metadata.host_receipt_steady_ns += 80_000_000
        self.assertFalse(tracker.sample_frame(session, 1, frame))
        self.assertFalse(tracker.rows)
        for sequence, offset in ((2, 80), (3, 90), (4, 170)):
            position.sample_metadata.sequence = sequence
            position.sample_metadata.host_receipt_steady_ns = (
                self.trace["start_ns"] + offset * 1_000_000
            )
            position.position.position = 0.1 if sequence == 4 else 0.0
            tracker.position(position)
        self.assertTrue(tracker.sample_frame(session, 1, frame))
        request = session.submit.call_args.args[0]
        self.assertEqual(request.measured.id.sequence, 2)
        self.assertEqual(tracker.rows[1]["input_feedback"]["sequence"], 2)
        self.assertEqual(tracker.latest.id.sequence, 4)
        self.assertAlmostEqual(tracker.latest.value, 0.1)
        position.sample_metadata.host_clock_id = "other-boot"
        with self.assertRaisesRegex(ValueError, "clock"):
            tracker.position(position)

    def test_gap_cancels_inference_and_resumes_on_a_fresh_pair(self):
        tracker = LivePanBridge(self.config, self.trace, Mock())
        tracker.session = session = Mock()
        tracker.generation = 1
        position, frame = [
            json_format.ParseDict(event["packet"], PerceptionPacket())
            for event in self.trace["events"][:2]
        ]
        position.position.position = 0
        tracker.now = lambda: frame.sample_metadata.host_receipt_steady_ns
        self.assertIsNone(tracker.latest)
        tracker.position(position)
        self.assertTrue(tracker.receive_frame(frame))
        session.cancel_pending.side_effect = tracker.pending.clear
        frame.sample_metadata.discontinuity = True
        frame.sample_metadata.sequence += 1
        frame.sample_metadata.host_receipt_steady_ns += 10_000_000
        self.assertFalse(tracker.receive_frame(frame))
        session.cancel_pending.assert_called_once()
        self.assertIsNone(tracker.latest)
        tracker.position(position)
        self.assertIsNone(tracker.latest)
        position.sample_metadata.sequence += 1
        position.sample_metadata.host_receipt_steady_ns = tracker.now()
        tracker.position(position)
        self.assertTrue(tracker.receive_frame(frame))
        session.cancel_pending.assert_called_once()
        self.assertEqual(session.submit.call_args.args[0].measured.id.sequence, 2)

    @asynccontextmanager
    async def tracking_frame(self, motor, choice, tick, *, error=None, tracker=None):
        if tracker is None:
            tracker = LivePanBridge(self.config, self.trace, motor)
        clock = ReplayClock()
        tracker.now = lambda: clock.now
        clock.advance(self.trace["start_ns"])
        position, frame = [
            json_format.ParseDict(event["packet"], PerceptionPacket())
            for event in self.trace["events"][:2]
        ]
        position.sample_metadata.native_unit = "sts3215_tick"
        position.position.position = tick
        frame.image.data = bytes(len(frame.image.data))

        async def answer(request):
            body = json.loads(request.content)
            labels = [
                "far_left",
                "pan_left",
                "near_left",
                "near_right",
                "pan_right",
                "far_right",
                "hold",
                "stop",
            ]
            self.assertEqual(
                [v["value"] for v in body["questions"][0]["choices"]], labels
            )
            content = body["input"][0]["content"]
            self.assertEqual(content[0]["data"]["actions"], labels)
            self.assertEqual(
                [part["type"] for part in content],
                ["input_json", "input_text", "input_image"],
            )
            result = dict(self.trace["events"][3]["answer"], choice=choice)
            result["probabilities"] = [
                {"value": name, "probability": float(name == choice)} for name in labels
            ]
            return httpx2.Response(
                200, json={"model": tracker.settings.model, "answers": [result]}
            )

        async with AsyncOpenAI(
            api_key="fixture",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(answer)),
        ) as api:
            task = asyncio.create_task(tracker.run(api))
            try:
                await asyncio.sleep(0)
                clock.advance(frame.sample_metadata.host_receipt_steady_ns)
                tracker.position(position)
                self.assertTrue(tracker.receive_frame(frame))
                yield tracker, clock, position, frame
            finally:
                if error is None:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    with self.assertRaisesRegex((RuntimeError, TimeoutError), error):
                        await asyncio.wait_for(task, 2)

    async def test_injected_runtime_thresholds_are_private_to_each_session(self):
        preset = self.config.SerializeToString(deterministic=True)
        runtime = LivePanTracking(self.config, self.trace).runtime
        motor = Mock()
        tracker = LivePanBridge(self.config, self.trace, motor, runtime=runtime)
        initial = tracker.thresholds
        tuned = replace(initial, min_confidence=0.87, max_displacement_rad=0.02)
        tracker.set_thresholds(tuned)
        self.trace["events"][3]["answer"]["confidence"] = 0.6
        async with self.tracking_frame(motor, "hold", 2048, tracker=tracker):
            await asyncio.wait_for(tracker.changed.wait(), 2)
            self.assertEqual(tracker.rows[1]["outcome"], "low_confidence")
            self.assertEqual(tracker.thresholds, tuned)
            tracker.set_thresholds(replace(tuned, min_confidence=0.9))
            self.assertEqual(self.config.SerializeToString(deterministic=True), preset)
            self.assertEqual(
                runtime.adapter.settings.min_confidence, initial.min_confidence
            )
        self.assertEqual(tracker.thresholds, initial)
        next_tracker = LivePanBridge(self.config, self.trace, motor, runtime=runtime)
        self.assertEqual(next_tracker.thresholds, initial)
        async with self.tracking_frame(motor, "hold", 2048, tracker=next_tracker):
            await asyncio.wait_for(next_tracker.changed.wait(), 2)
            self.assertEqual(next_tracker.rows[1]["outcome"], "no_command")
        self.assertEqual(self.config.SerializeToString(deterministic=True), preset)
        motor.enable.assert_not_called()
        motor.publish.assert_not_called()

    async def test_live_thresholds_apply_to_new_frames_only(self):
        motor = Mock()
        preset = self.config.SerializeToString()
        self.trace["events"][3]["answer"]["confidence"] = 0.6
        async with self.tracking_frame(motor, "hold", 2048) as state:
            tracker, clock, position, frame = state
            initial = tracker.thresholds
            tracker.set_thresholds(initial)
            self.assertTrue(tracker.pending)
            tracker.set_thresholds(replace(initial, min_confidence=0.7))
            self.assertFalse(tracker.pending)
            self.assertEqual(tracker.rows[1]["outcome"], "inactive")
            self.assertTrue(tracker.rows[1]["thresholds_changed"])
            self.assertEqual(tracker.rows[1]["thresholds"]["min_confidence"], 0.5)
            for minimum, displacement, expected in (
                (0.7, 0.03, "low_confidence"),
                (0.6, 0.03, "feedback_moved"),
                (0.6, 0.12, "no_command"),
                (0.0, 0.0, "feedback_moved"),
            ):
                tracker.set_thresholds(
                    replace(
                        initial,
                        min_confidence=minimum,
                        max_displacement_rad=displacement,
                    )
                )
                tracker.changed.clear()
                clock.advance(tracker.now() + tracker.sample_period_ns)
                for packet in (position, frame):
                    packet.sample_metadata.sequence += 1
                    packet.sample_metadata.host_receipt_steady_ns = tracker.now()
                tracker.position(position)
                self.assertTrue(tracker.receive_frame(frame))
                clock.advance(tracker.now() + 1_000_000)
                position.sample_metadata.sequence += 1
                position.sample_metadata.host_receipt_steady_ns = tracker.now()
                position.position.position += 30
                tracker.position(position)
                await asyncio.wait_for(tracker.changed.wait(), 2)
                row = tracker.rows[len(tracker.rows)]
                self.assertEqual(row["outcome"], expected)
                self.assertEqual(
                    row["thresholds"],
                    dict(min_confidence=minimum, max_displacement_rad=displacement),
                )
            self.assertEqual(self.config.SerializeToString(), preset)
            motor.enable.assert_not_called()
            motor.publish.assert_not_called()

    async def test_threshold_change_discards_queued_command(self):
        motor = Mock()
        async with self.tracking_frame(motor, "pan_left", 2048) as state:
            tracker = state[0]

            async def retune(event):
                tracker._receipt = event
                tracker.set_thresholds(
                    replace(tracker.thresholds, max_displacement_rad=0.12)
                )

            tracker._move = retune
            await asyncio.wait_for(tracker.changed.wait(), 2)
            self.assertFalse(tracker.pending)
            self.assertIsNone(tracker._receipt)
            self.assertTrue(tracker.rows[1]["thresholds_changed"])
            self.assertEqual(tracker.rows[1]["outcome"], "not_published")
            motor.enable.assert_not_called()
            motor.publish.assert_not_called()

    async def test_cancel_pending_enable_latches_stop(self):
        entered = asyncio.Event()

        async def enable():
            entered.set()
            await asyncio.Future()

        motor = Mock(enable=enable, disable=AsyncMock(), stop=AsyncMock())
        async with self.tracking_frame(motor, "pan_left", 2048):
            await asyncio.wait_for(entered.wait(), 2)
        motor.stop.assert_awaited_once()
        motor.disable.assert_not_awaited()
        motor.publish.assert_not_called()

    async def test_cancel_after_acknowledged_enable_uses_normal_disable(self):
        for moving in (False, True):
            with self.subTest(moving=moving):
                tracker = LivePanBridge(self.config, self.trace, Mock())
                async with self.enabled_pan(tracker, moving=moving):
                    tracker.set_goal(None)
                tracker.motor.disable.assert_awaited_once()
                tracker.motor.stop.assert_not_awaited()
                self.assertEqual(tracker.motor.publish.call_count, int(moving))

    @asynccontextmanager
    async def enabled_pan(self, tracker, *, moving, error=None):
        enabled, published = asyncio.Event(), asyncio.Event()
        motor = tracker.motor
        motor.enable = AsyncMock(side_effect=enabled.set)
        motor.publish.side_effect = lambda tick: published.set()
        motor.disable = AsyncMock()
        motor.stop = AsyncMock()
        async with self.tracking_frame(
            motor, "pan_left", 2048, tracker=tracker, error=error
        ) as state:
            _, clock, position, frame = state

            def feedback(tick=2048, *, valid=True, elapsed_ms=1, delay_ms=0):
                clock.advance(clock.now + elapsed_ms * 1_000_000)
                position.sample_metadata.sequence += 1
                position.sample_metadata.host_receipt_steady_ns = (
                    clock.now - delay_ms * 1_000_000
                )
                position.sample_metadata.measurement_valid = valid
                position.position.position = tick
                tracker.position(position)

            await asyncio.wait_for(enabled.wait(), 2)
            if moving:
                feedback()
                await asyncio.wait_for(published.wait(), 2)
            yield feedback, position, frame

    async def test_invalid_feedback_latches_stop_even_if_replaced_before_wakeup(self):
        for moving in (False, True):
            for recovered in (False, True):
                with self.subTest(moving=moving, recovered=recovered):
                    tracker = LivePanBridge(self.config, self.trace, Mock())
                    async with self.enabled_pan(
                        tracker,
                        moving=moving,
                        error="Pan feedback invalid while enabled",
                    ) as state:
                        feedback = state[0]
                        feedback(valid=False)
                        if recovered:
                            feedback()
                    tracker.motor.stop.assert_awaited_once()
                    tracker.motor.disable.assert_not_awaited()
                    self.assertEqual(tracker.motor.publish.call_count, int(moving))
                    self.assertEqual(tracker.rows[1]["motor_status"], "failed")

    async def test_invalid_feedback_blocks_queued_retarget(self):
        tracker = LivePanBridge(self.config, self.trace, Mock())
        record = tracker.record
        queued = asyncio.Event()

        def on_record(event):
            record(event)
            if event.request_id.sequence == 2 and tracker._receipt is not None:
                feedback(2038, valid=False)
                feedback(2038)
                queued.set()

        tracker.record = on_record
        async with self.enabled_pan(
            tracker, moving=True, error="Pan feedback invalid while enabled"
        ) as state:
            feedback, _, frame = state
            feedback(2038, elapsed_ms=300)
            feedback(2038, elapsed_ms=210)
            frame.sample_metadata.sequence += 1
            frame.sample_metadata.host_receipt_steady_ns = tracker.now()
            self.assertTrue(tracker.receive_frame(frame))
            await asyncio.wait_for(queued.wait(), 2)
        tracker.motor.stop.assert_awaited_once()
        tracker.motor.disable.assert_not_awaited()
        tracker.motor.publish.assert_called_once()
        self.assertEqual(tracker.rows[2]["outcome"], "not_published")
        self.assertFalse(tracker.pending)

    async def test_encoder_exception_before_cancellation_latches_stop(self):
        for moving in (False, True):
            for fault in ("source", "sequence"):
                with self.subTest(moving=moving, fault=fault):
                    tracker = LivePanBridge(self.config, self.trace, Mock())
                    async with self.enabled_pan(tracker, moving=moving) as state:
                        position = state[1]
                        if fault == "source":
                            position.sample_metadata.source_instance_id = "changed"
                        else:
                            position.sample_metadata.sequence = 0
                        with self.assertRaisesRegex(ValueError, fault):
                            tracker.position(position)
                        tracker.set_goal(None)
                    tracker.motor.stop.assert_awaited_once()
                    tracker.motor.disable.assert_not_awaited()
                    self.assertEqual(tracker.motor.publish.call_count, int(moving))
                    self.assertEqual(tracker.rows[1]["motor_status"], "failed")

    async def test_arrival_deadline_uses_receipt_time_before_updating_motion(self):
        for receipt_ms in (910, 920, 940):
            with self.subTest(receipt_ms=receipt_ms):
                tracker = LivePanBridge(self.config, self.trace, Mock())
                late = receipt_ms >= 920
                error = "Pan target not reached before deadline" if late else None
                async with self.enabled_pan(tracker, moving=True, error=error) as state:
                    feedback = state[0]
                    row = tracker.rows[1]

                    async def processed():
                        while tracker._feedback.is_set():
                            await asyncio.sleep(0)

                    for tick in (2030, 2010):
                        feedback(tick, elapsed_ms=300)
                        await asyncio.wait_for(processed(), 2)
                    feedback(
                        row["published_tick"], elapsed_ms=340, delay_ms=940 - receipt_ms
                    )
                    if not late:
                        await asyncio.wait_for(processed(), 2)
                tracker.motor.publish.assert_called_once()
                if late:
                    tracker.motor.stop.assert_awaited_once()
                    tracker.motor.disable.assert_not_awaited()
                    self.assertEqual(row["motor_status"], "failed")
                    self.assertNotIn("arrived_ns", row)
                else:
                    tracker.motor.disable.assert_awaited_once()
                    tracker.motor.stop.assert_not_awaited()
                    self.assertEqual(row["motor_status"], "reached")
                    self.assertEqual(row["arrived_ns"], row["sent_ns"] + 910_000_000)

    async def test_pan_continues_past_previous_demo_endpoints(self):
        for choice, origin, target in (
            ("pan_right", 2368, 2434),
            ("pan_left", 1728, 1662),
            ("pan_right", 3260, 3269),
            ("pan_left", 664, 655),
        ):
            with self.subTest(choice=choice):
                enabled = asyncio.Event()
                published = asyncio.Event()
                motor = Mock(
                    enable=AsyncMock(side_effect=enabled.set),
                    publish=Mock(side_effect=lambda tick: published.set()),
                    disable=AsyncMock(),
                )
                async with self.tracking_frame(motor, choice, origin) as state:
                    tracker, clock, position, _ = state
                    await asyncio.wait_for(enabled.wait(), 2)
                    clock.advance(tracker.now() + 1_000_000)
                    position.sample_metadata.sequence += 1
                    position.sample_metadata.host_receipt_steady_ns = tracker.now()
                    tracker.position(position)
                    await asyncio.wait_for(published.wait(), 2)
                    motor.publish.assert_called_once_with(target)

    async def test_exactly_six_ticks_skips_enable_after_radian_conversion(self):
        motor = Mock(enable=AsyncMock(), disable=AsyncMock())
        async with self.tracking_frame(motor, "near_left", 680) as state:
            tracker, clock, position, _ = state
            position.sample_metadata.sequence += 1
            position.sample_metadata.host_receipt_steady_ns = clock.now
            position.position.position = 662
            tracker.position(position)
            await asyncio.wait_for(tracker.changed.wait(), 2)
            row = tracker.rows[1]
            self.assertEqual(row["motor_status"], "within_tolerance")
            self.assertEqual((row["from_ticks"], row["target_tick"]), (662, 656))
            motor.enable.assert_not_awaited()
            motor.publish.assert_not_called()

    async def test_target_crossed_before_retarget_cancels_the_longer_pan(self):
        settings = self.config.ai.models.single_models[0].openai_decisions_config
        settings.policy.questions[0].tracking.horizontal_focal_length_widths = 2.0
        motor = Mock(enable=AsyncMock(), disable=AsyncMock())
        async with self.tracking_frame(motor, "near_right", 2048) as state:
            tracker, clock, position, _ = state
            active = dict(
                goal_revision=tracker.goal_revision,
                sent_ns=clock.now - 1,
                motor_status="moving",
                from_ticks=2000,
                published_tick=2196,
            )

            def advance(tick):
                clock.advance(clock.now + 1_000_000)
                position.sample_metadata.sequence += 1
                position.sample_metadata.host_receipt_steady_ns = clock.now
                position.position.position = tick
                tracker.position(position)

            async def retarget(event):
                tracker._receipt = event
                advance(2062)
                await tracker._track(active, tracker.segment)

            tracker._move = retarget
            advance(2059)
            await asyncio.wait_for(tracker.changed.wait(), 2)
            self.assertEqual(active["motor_status"], "cancelled")
            self.assertEqual(tracker.rows[1]["motor_status"], "target_passed")
            self.assertEqual(tracker.rows[1]["outcome"], "not_published")
            motor.publish.assert_not_called()

    async def test_pan_at_limit_skips_enable_and_keeps_tracking(self):
        pan = self.config.robot.actions.single_actions[0].actuator
        for choice, limit, gap in (
            ("pan_right", pan.operational_upper_limit, -5),
            ("pan_left", pan.operational_lower_limit, 6),
        ):
            with self.subTest(choice=choice):
                motor = Mock(enable=AsyncMock(), disable=AsyncMock())
                async with self.tracking_frame(motor, choice, limit + gap) as state:
                    tracker = state[0]
                    await asyncio.wait_for(tracker.changed.wait(), 2)
                    row = tracker.rows[1]
                    self.assertEqual(row["motor_status"], "at_travel_limit")
                    self.assertEqual(row["target_tick"], limit)
                    self.assertEqual(row["outcome"], "not_published")
                    self.assertNotIn("sent_ns", row)
                    self.assertNotIn("arrived_ns", row)
                    self.assertFalse(tracker.pending)
                    self.assertEqual(tracker.goal, self.trace["goal"])
                    motor.enable.assert_not_awaited()
                    motor.publish.assert_not_called()

    async def test_stop_or_expiry_during_enable_prevents_publication(self):
        for reason in (
            "stop",
            "thresholds",
            "expire",
            "moved",
            "stalled",
            "at_limit",
            "encoder_gap",
            "camera_gap",
        ):
            with self.subTest(reason=reason):
                entered = asyncio.Event()
                release = asyncio.Event()
                stopped = asyncio.Event()

                async def enable():
                    entered.set()
                    await release.wait()

                motor = Mock(enable=enable, disable=AsyncMock(side_effect=stopped.set))
                pan = self.config.robot.actions.single_actions[0].actuator
                tick = pan.operational_lower_limit + 7 if reason == "at_limit" else 2048
                async with self.tracking_frame(motor, "pan_left", tick) as state:
                    tracker, clock, position, frame = state
                    await asyncio.wait_for(entered.wait(), 2)
                    if reason == "stop":
                        tracker.set_goal(None)
                    elif reason == "thresholds":
                        tracker.set_thresholds(
                            replace(tracker.thresholds, min_confidence=0.4)
                        )
                        self.assertTrue(tracker.rows[1]["thresholds_changed"])
                    elif reason == "expire":
                        clock.advance(tracker.now() + 500_000_000)
                    elif reason == "camera_gap":
                        frame.sample_metadata.sequence += 1
                        frame.sample_metadata.discontinuity = True
                        self.assertFalse(tracker.receive_frame(frame))
                        self.assertIsNone(tracker.latest)
                    elif reason == "encoder_gap":
                        position.sample_metadata.sequence += 1
                        position.sample_metadata.discontinuity = True
                        tracker.position(position)
                    release.set()
                    if reason in ("moved", "camera_gap", "encoder_gap", "at_limit"):
                        await asyncio.sleep(0)
                        clock.advance(tracker.now() + 1_000_000)
                        position.sample_metadata.sequence += 1
                        position.sample_metadata.host_receipt_steady_ns = tracker.now()
                        position.sample_metadata.discontinuity = False
                        if reason == "moved":
                            position.position.position += 65
                        if reason == "at_limit":
                            position.position.position -= 1
                        tracker.position(position)
                    await asyncio.wait_for(stopped.wait(), 2)
                    motor.publish.assert_not_called()
                    motor.disable.assert_awaited_once()
                    self.assertIsNone(tracker.rows[1]["command_rad"])
                    if reason == "at_limit":
                        self.assertEqual(
                            tracker.rows[1]["motor_status"], "at_travel_limit"
                        )

    async def test_only_fresh_goal_steps_reach_the_servo(self):
        config, trace = self.config, self.trace
        config.robot.actions.single_actions[0].actuator.operational_upper_limit = 2373
        settings = config.ai.models.single_models[0].openai_decisions_config
        settings.deadline_ms = settings.max_receipt_age_ms = 1000
        tracker = LivePanTracking(config, trace)
        clock = ReplayClock()
        tracker.now = lambda: clock.now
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
                self.assertTrue(image.startswith("data:image/jpeg;base64,"))
                self.assertEqual(decoded.format, "JPEG")
                self.assertEqual(decoded.size, (5, 1))
                calls.append(decoded.convert("RGB").tobytes())
            self.assertEqual(len(content), 3)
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
            schedule_at=clock.schedule,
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
                clock.advance(stamp)
                for packet in (frame, position):
                    packet.sample_metadata.host_receipt_steady_ns = stamp
                    packet.sample_metadata.sequence = index + 1
                position.position.position = 0.45 if index == 4 else 0.0
                tracker.position(position)
                pixels = bytearray(15)
                if x is not None:
                    pixels[x * 3 + 1] = 255
                frame.image.data = bytes(pixels)
                images.append(bytes(pixels))
                self.assertTrue(tracker.sample_frame(session, generation, frame))
                self.assertFalse(tracker.sample_frame(session, generation, frame))
                if index == 0:
                    clock.advance(stamp + 500_000_000)
                    self.assertFalse(tracker.sample_frame(session, generation, frame))
                while tracker.pending:
                    tracker.changed.clear()
                    await asyncio.wait_for(tracker.changed.wait(), 2)
                if index:
                    self.assertFalse(tracker.sample_frame(session, generation, frame))
            self.assertEqual(len(calls), len(images))
            for original, received in zip(images, calls):
                self.assertEqual(any(original), any(received))
            self.assertEqual(ticks, [1983, 2276, 2113, 2113, 2032, 2081])
            self.assertIsNone(tracker.pan_tick(decisions[-1], feedback))
            tracker.set_goal(None)
            tracker.set_goal("blue mug")
            frame.sample_metadata.sequence += 1
            self.assertTrue(tracker.sample_frame(session, generation, frame))
            session.stop()


if __name__ == "__main__":
    unittest.main()
