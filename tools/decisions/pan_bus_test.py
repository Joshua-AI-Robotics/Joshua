import asyncio
import os
import secrets
import subprocess
import time
import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx2
from google.protobuf import text_format
from openai import AsyncOpenAI

from ai.inference.motor_policy import (
    EvidenceSample,
    MeasuredPosition,
    NoCommand,
    PolicyRequest,
    RequestId,
    Rgb8,
    SampleId,
)
from ai.inference.proto.motor_policy_pb2 import MotorPolicy
from ai.models.registry import create_adapter
from config.proto.config_pb2 import Config
from ros2.utils.ros_python_paths import setup_import_paths
from tools.decisions.pan_command import TargetObservation, stop_pan, verified_pan_tick
from tools.decisions.sts_bus_fixture import SimulatedSts


class PanBusTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
        self.config = text_format.Parse(
            (
                self.root
                / "config/config_preset/example/decisions_tracking_hardware.pbtxt"
            ).read_text(),
            Config(),
        )
        model = self.config.ai.models.single_models[0]
        self.settings = model.decisions_config
        self.settings.deadline_ms = 5000
        self.settings.max_receipt_age_ms = 5000
        self.adapter = create_adapter(model, self.config)
        self.bus = SimulatedSts()
        self.addCleanup(self.bus.close)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        node_name = "pan_trial_" + secrets.token_hex(6)
        topic = f"/{node_name}/pan/position"
        bus_config = text_format.Parse(
            (self.root / "tools/decisions/testdata/pan_bus.pbtxt").read_text(),
            Config(),
        )
        bus_config.robot.boards[0].comm.serial_config.port = self.bus.port
        self.actuator = bus_config.robot.actions.single_actions[0].actuator
        path = Path(self.temp.name) / "bus.pbtxt"
        path.write_text(text_format.MessageToString(bus_config))
        environment = patch.dict(
            os.environ,
            ROS_DOMAIN_ID=str(30 + secrets.randbelow(60)),
            ROS_LOCALHOST_ONLY="1",
            ROS_LOG_DIR=self.temp.name,
        )
        environment.start()
        self.addCleanup(environment.stop)
        setup_import_paths()
        import rclpy
        from std_msgs.msg import Float32
        from std_srvs.srv import Trigger

        self.ros = rclpy
        self.message = Float32
        self.trigger = Trigger
        rclpy.init()
        self.addCleanup(rclpy.shutdown)
        self.node = rclpy.create_node(node_name + "_test")
        self.addCleanup(self.node.destroy_node)
        self.pub = self.node.create_publisher(Float32, topic, 1)
        self.enable = self.node.create_client(Trigger, f"/{node_name}/pan/enable")
        self.stop = self.node.create_client(Trigger, f"/{node_name}/pan/stop")
        self.process = subprocess.Popen(
            [
                self.root / "ros2/actuator_subscriber",
                node_name,
                "1",
                path,
                "--ros-args",
                "-r",
                f"/pan/position:={topic}",
            ]
        )
        self.addCleanup(self.shutdown_process)
        await self.until(
            lambda: self.pub.get_subscription_count() == 1
            and self.enable.service_is_ready()
            and self.stop.service_is_ready()
        )
        self.assertEqual(self.bus.torque_writes, [False])
        self.assertEqual(self.bus.goals, [])
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.result = asyncio.Queue()
        self.checked = []

    def shutdown_process(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise

    async def until(self, predicate):
        async def poll():
            while not predicate():
                self.assertIsNone(self.process.poll(), "Actuator node exited")
                if self.bus.error:
                    raise self.bus.error
                self.ros.spin_once(self.node, timeout_sec=0)
                await asyncio.sleep(0.005)

        await asyncio.wait_for(poll(), 10)

    async def service(self, client):
        future = client.call_async(self.trigger.Request())
        await self.until(future.done)
        return future.result()

    async def respond(self, request):
        if self.choice is None:
            self.entered.set()
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                await self.release.wait()
            choice = "target_right"
        else:
            choice = self.choice
        labels = [c.label for c in self.settings.policy.questions[0].choices]
        probabilities = [
            {
                "value": label,
                "probability": (
                    self.confidence
                    if label == choice
                    else (1 - self.confidence) / (len(labels) - 1)
                ),
            }
            for label in labels
        ]
        answer = dict(
            type="choice",
            name="target_location",
            choice=choice,
            confidence=self.confidence,
            probabilities=probabilities,
        )
        return httpx2.Response(
            200, json={"model": self.settings.model, "answers": [answer]}
        )

    def record(self, event):
        if event.phase == "result":
            self.result.put_nowait(event.evaluation.result)

    def dispatch(self, result):
        tick = verified_pan_tick(
            self.settings,
            self.actuator,
            self.request,
            result,
            self.observation,
            self.feedback,
            time.monotonic_ns(),
        )
        self.checked.append(tick)
        if tick is not None:
            self.pub.publish(self.message(data=float(tick)))

    def submit(
        self, session, sequence, choice, centers, confidence=1.0, distractor=None
    ):
        self.choice, self.confidence = choice, confidence
        now = time.monotonic_ns()
        pixels = bytearray(200 * 3)
        for x, color in [(x, b"\xff\x00\x00") for x in centers] + (
            [(distractor, b"\x00\x00\xff")] if distractor is not None else []
        ):
            start = 3 * round(x * 199)
            pixels[start : start + 3] = color
        frame = EvidenceSample(
            "frame", SampleId("camera", 0, sequence), Rgb8(200, 1, bytes(pixels)), now
        )
        target = EvidenceSample(
            "target", SampleId("operator", 0, sequence), "red mug", now
        )
        cal = self.settings.policy.questions[0].tracking.calibration
        angle = (self.bus.position - cal.zero) * cal.radians_per_unit
        self.feedback = MeasuredPosition(
            "pan",
            SampleId("encoder", 0, sequence),
            angle,
            MotorPolicy.Joint.RADIANS,
            now,
        )
        self.request = PolicyRequest(
            1,
            RequestId("bench", "preset", self.generation, sequence),
            "target_location",
            (frame, target),
            self.feedback,
        )
        self.observation = TargetObservation(
            self.request.id, frame.id, target.id, centers
        )
        self.assertIsNone(session.submit(self.request))

    @asynccontextmanager
    async def tracking_session(self):
        async with AsyncOpenAI(
            api_key="fixture",
            http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(self.respond)
            ),
        ) as api, self.adapter.session(
            run="bench",
            config_id="preset",
            record=self.record,
            sink=self.dispatch,
            client=api,
            latest_feedback=lambda: self.feedback,
        ) as session:
            self.generation = session.start(
                trigger="frame",
                sources={"frame": ("camera", 0), "target": ("operator", 0)},
                feedback=("encoder", 0),
            )
            enabled = await self.service(self.enable)
            self.assertTrue(enabled.success, enabled.message)
            self.assertTrue(self.bus.torque)
            try:
                yield session
            finally:
                self.release.set()

    async def test_calibrated_tracking_and_operator_stop(self):
        async with self.tracking_session() as session:
            cases = [
                ("mug-425-bottle-right", 1, "target_left", (0.425,), 0.93, 0.8),
                ("matched-425", 1, "target_left", (0.425,), 0.93, None),
                ("wrong-object-left", 1, "target_left", (), 0.87, 0.2),
                ("two-mugs--0.58", 1, "target_left", (0.2, 0.8), 0.87, None),
                ("matched-405", 1, "target_left", (0.405,), 0.98, None),
                ("mug-425-bottle-right", 2, "target_left", (0.425,), 0.93, 0.8),
                ("matched-425", 2, "target_left", (0.425,), 0.93, None),
                ("wrong-object-right", 2, "target_right", (), 0.93, 0.8),
                ("matched-405", 2, "target_left", (0.405,), 0.98, None),
                ("wrong-object-left", 2, "target_left", (), 0.87, 0.2),
            ]
            for sequence, (
                scene,
                trial,
                choice,
                centers,
                confidence,
                blue,
            ) in enumerate(cases):
                with self.subTest(scene=scene, trial=trial):
                    self.submit(session, sequence, choice, centers, confidence, blue)
                    candidate = await asyncio.wait_for(self.result.get(), 2)
                    self.assertNotIsInstance(candidate.outcome, NoCommand)
                    self.assertIsNone(self.checked[sequence])
            self.assertEqual(self.checked, [None] * len(cases))
            for seq, choice, x, tick in [
                (10, "target_left", 0.1, 1983),
                (11, "target_right", 0.9, 2113),
            ]:
                self.submit(session, seq, choice, (x,))
                result = await asyncio.wait_for(self.result.get(), 2)
                self.assertEqual(self.checked[-1], tick)
                await self.until(lambda: self.bus.goals and self.bus.goals[-1] == tick)
            self.assertEqual(self.bus.goals, [2048, 1983, 2113])
            self.check_admission(result)
            self.assertEqual(self.bus.advance(8), 2056)
            self.submit(session, 12, None, (0.9,))
            await asyncio.wait_for(self.entered.wait(), 2)
            self.assertNotEqual(self.bus.position, self.bus.goals[-1])
            await stop_pan(session, lambda: self.service(self.stop))
            stopped = await asyncio.wait_for(self.result.get(), 2)
            self.assertEqual(stopped.outcome, NoCommand.INACTIVE)
            self.assertEqual(self.bus.advance(100), 2056)
            self.assertEqual(self.bus.torque_writes, [False, True, False])
        self.assertEqual(self.bus.goals, [2048, 1983, 2113])
        self.assertEqual(len(self.checked), 12)

    async def test_single_jog_from_stale_goal(self):
        self.bus.position = 1812
        self.assertEqual(self.bus.goal, 0)
        self.assertEqual(self.bus.goal_speed, 0)
        enabled = await self.service(self.enable)
        self.assertTrue(enabled.success, enabled.message)
        self.assertEqual(self.bus.energized_goals, [1812])
        self.assertEqual(self.bus.advance(100), 1812)
        self.assertEqual(self.bus.goal_speed, self.actuator.sts3215_config.move_speed)
        self.pub.publish(self.message(data=1820.0))
        await self.until(lambda: self.bus.goal == 1820)
        self.assertEqual(self.bus.advance(100), 1820)
        stopped = await self.service(self.stop)
        self.assertTrue(stopped.success, stopped.message)
        self.assertFalse(self.bus.torque)
        self.assertEqual(self.bus.advance(100), 1820)
        self.assertEqual(self.bus.goals, [1812, 1820])

    async def test_goal_write_can_engage_torque(self):
        self.bus.position = 1812
        self.bus.goal_engages_torque = True
        enabled = await self.service(self.enable)
        self.assertTrue(enabled.success, enabled.message)
        self.assertEqual(self.bus.energized_goals, [1812])
        self.assertEqual(self.bus.torque_writes, [False])
        self.assertEqual(self.bus.advance(100), 1812)
        self.assertTrue((await self.service(self.stop)).success)

    async def test_goal_change_on_enable_triggers_disable(self):
        self.bus.reset_goal_on_enable = True
        self.assertFalse((await self.service(self.enable)).success)
        self.assertIn(True, self.bus.torque_writes)
        self.assertFalse(self.bus.torque)
        self.assertEqual(self.bus.goals, [2048])

    async def test_unconfirmed_goal_rejects_enable(self):
        self.bus.ignore_goal = True
        enabled = await self.service(self.enable)
        self.assertFalse(enabled.success)
        self.assertEqual(self.bus.goals, [2048])
        self.assertEqual(self.bus.energized_goals, [])
        self.assertFalse(self.bus.torque)

    async def test_outside_servo_limits_rejects_hold(self):
        self.bus.limits = (2100, 3269)
        self.assertFalse((await self.service(self.enable)).success)
        self.assertEqual(self.bus.goals, [])
        self.assertEqual(self.bus.energized_goals, [])

    async def test_moving_servo_rejects_hold(self):
        self.bus.velocity = 1
        self.assertFalse((await self.service(self.enable)).success)
        self.assertEqual(self.bus.goals, [])
        self.assertEqual(self.bus.energized_goals, [])

    async def test_relative_mode_rejects_hold(self):
        self.bus.mode = 3
        self.assertFalse((await self.service(self.enable)).success)
        self.assertEqual(self.bus.goals, [])
        self.assertEqual(self.bus.energized_goals, [])

    async def test_bus_reports_failed_stop(self):
        async with self.tracking_session() as session:
            self.submit(session, 0, None, (0.9,))
            await asyncio.wait_for(self.entered.wait(), 2)
            self.bus.reject_disable = True
            with self.assertRaisesRegex(RuntimeError, "Pan stop failed"):
                await stop_pan(session, lambda: self.service(self.stop))
            stopped = await asyncio.wait_for(self.result.get(), 2)
            self.assertEqual(stopped.outcome, NoCommand.INACTIVE)
        self.assertTrue(self.bus.torque)
        self.assertEqual(self.checked, [])
        self.assertEqual(self.bus.goals, [2048])

    def check_admission(self, result):
        now = self.feedback.received_monotonic_ns

        def tick(
            observation=self.observation, candidate=result, latest=self.feedback, at=now
        ):
            return verified_pan_tick(
                self.settings,
                self.actuator,
                self.request,
                candidate,
                observation,
                latest,
                at,
            )

        with self.subTest("sample identity, unique target, direction, freshness"):
            for observation in [
                None,
                replace(
                    self.observation, request_id=replace(self.request.id, generation=2)
                ),
                replace(self.observation, frame=self.observation.target),
                replace(self.observation, target=self.observation.frame),
            ]:
                self.assertIsNone(tick(observation))
            for x in (0.1, 0.4, 0.6, float("nan"), -0.01, 1.01):
                self.assertIsNone(tick(replace(self.observation, centers_x=(x,))))
            self.assertIsNone(tick(at=result.expires_monotonic_ns))
            self.assertIsNone(tick(latest=replace(self.feedback, value=0.2)))
        with patch.object(self, "actuator", type(self.actuator)()):
            self.assertIsNone(tick())
        old_limit = self.actuator.operational_upper_limit
        self.actuator.operational_upper_limit = 2100
        self.assertIsNone(tick())
        self.actuator.operational_upper_limit = old_limit
        cal = self.settings.policy.questions[0].tracking.calibration
        original = type(cal)()
        original.CopyFrom(cal)
        cal.radians_per_unit *= -1
        self.assertEqual(tick(), 1983)
        cal.zero = 0
        self.assertIsNone(tick())
        cal.CopyFrom(original)
        cal.native_unit = "degree"
        self.assertIsNone(tick())
        cal.CopyFrom(original)


if __name__ == "__main__":
    unittest.main()
