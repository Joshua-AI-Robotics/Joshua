import asyncio
import json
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
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.named_action_policy import (
    EvidenceSample,
    MeasuredPosition,
    NoCommand,
    PolicyRequest,
    RequestId,
    Rgb8,
    SampleId,
)
from ai.inference.proto.named_action_policy_pb2 import NamedActionPolicy
from ai.models.registry import create_adapter
from config.proto.config_pb2 import Config
from ros2.utils.ros_python_paths import setup_import_paths
from tools.decisions.hardware_demo import (
    local_receipt_clock,
    pan_endpoint,
    run_hardware,
)
from tools.decisions.live_pan_tracking import LivePanBridge
from tools.decisions.pan_command import verified_pan_tick
from tools.decisions.ros_pan import RosPanMotor, subscribe_pan_inputs
from tools.decisions.sts_bus_fixture import SimulatedSts


class PanBusFixture(unittest.IsolatedAsyncioTestCase):
    board_node = False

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
        remap = ["--ros-args", "-r", f"/pan/position:={topic}"]
        if self.board_node:
            bus_config = self.config
            bindings = model.node.subscriptions
            for sensor, sub in zip(
                bus_config.robot.perceptions.single_perceptions, bindings
            ):
                sub.topic = f"/{node_name}/pan" + sub.topic
                sensor.node.publishers[0].topic = sub.topic
            executable = "ros2/board_pubsub"
        else:
            bus_config = text_format.Parse(
                (self.root / "tools/decisions/testdata/pan_bus.pbtxt").read_text(),
                Config(),
            )
            executable = "ros2/actuator_subscriber"
        bus_config.robot.boards[0].comm.serial_config.port = self.bus.port
        action = bus_config.robot.actions.single_actions[0]
        self.actuator = action.actuator
        self.actuator.sts3215_config.move_speed = (
            self.config.robot.actions.single_actions[
                0
            ].actuator.sts3215_config.move_speed
        )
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
        self.node = rclpy.create_node(node_name + "_test", cli_args=remap)
        self.addCleanup(self.node.destroy_node)
        self.topic = topic
        self.prefix = f"/{node_name}/pan"
        self.pub = self.node.create_publisher(Float32, topic, 1)
        self.enable = self.node.create_client(Trigger, f"/{node_name}/pan/enable")
        self.stop = self.node.create_client(Trigger, f"/{node_name}/pan/stop")
        self.process = subprocess.Popen(
            [
                self.root / executable,
                node_name,
                str(action.node.id),
                path,
                *remap,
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

    async def stop_session(self, session):
        try:
            session.stop()
        finally:
            reply = await self.service(self.stop)
            if not reply.success:
                raise RuntimeError(f"Pan stop failed: {reply.message}")

    async def respond(self, request):
        body = json.loads(request.content)
        (question,) = body["questions"]
        if question["name"] == "operator_intent":
            capabilities = body["input"][0]["content"][0]["data"]["capabilities"]
            cal = self.settings.policy.questions[0].tracking.calibration
            self.assertEqual(
                capabilities["range_rad"],
                [(tick - cal.zero) * cal.radians_per_unit for tick in (655, 3269)],
            )
            choice = "center_subject"
        elif self.choice is None:
            self.entered.set()
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                await self.release.wait()
            choice = "pan_right"
        else:
            choice = self.choice
        labels = [c["value"] for c in question["choices"]]
        probabilities = [
            {"value": label, "probability": float(label == choice)} for label in labels
        ]
        answer = dict(
            type="choice",
            name=question["name"],
            choice=choice,
            confidence=1.0,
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
            self.feedback,
            time.monotonic_ns(),
        )
        self.checked.append(tick)
        if tick is not None:
            self.pub.publish(self.message(data=float(tick)))

    def submit(self, session, sequence, choice):
        self.choice = choice
        now = time.monotonic_ns()
        frame = EvidenceSample(
            "frame", SampleId("camera", 0, sequence), Rgb8(1, 1, b"rgb"), now
        )
        goal = EvidenceSample(
            "goal",
            SampleId("operator", 0, sequence),
            json.dumps({"instruction": "Pan right once."}),
            now,
        )
        cal = self.settings.policy.questions[0].tracking.calibration
        angle = (self.bus.position - cal.zero) * cal.radians_per_unit
        self.feedback = MeasuredPosition(
            "pan",
            SampleId("encoder", 0, sequence),
            angle,
            NamedActionPolicy.Joint.RADIANS,
            now,
        )
        self.request = PolicyRequest(
            1,
            RequestId("bench", "preset", self.generation, sequence),
            "next_action",
            (frame, goal),
            self.feedback,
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
                sources={"frame": ("camera", 0), "goal": ("operator", 0)},
                feedback=("encoder", 0),
            )
            enabled = await self.service(self.enable)
            self.assertTrue(enabled.success, enabled.message)
            self.assertTrue(self.bus.torque)
            try:
                yield session
            finally:
                self.release.set()

    def sensor_publishers(self):
        from std_msgs.msg import UInt8MultiArray

        bindings = self.config.ai.models.single_models[0].node.subscriptions
        if not self.board_node:
            for sub in bindings:
                sub.topic = self.prefix + sub.topic
        camera = self.node.create_publisher(UInt8MultiArray, bindings[0].topic, 5)
        encoder = (
            None
            if self.board_node
            else self.node.create_publisher(UInt8MultiArray, bindings[1].topic, 5)
        )
        clock = local_receipt_clock() if self.board_node else "fixture"

        def sample(sequence, frame=False):
            packet = PerceptionPacket()
            meta = packet.sample_metadata
            meta.sequence = sequence
            meta.host_receipt_steady_ns = time.monotonic_ns()
            meta.host_clock_id = clock
            meta.measurement_valid = True
            if frame:
                meta.source_instance_id = "camera"
                packet.image.width = packet.image.height = 1
                packet.image.channels = 3
                packet.image.encoding = "rgb8"
                packet.image.data = bytes(3)
                camera.publish(UInt8MultiArray(data=packet.SerializeToString()))
                return
            meta.source_instance_id = "encoder"
            meta.native_unit = "sts3215_tick"
            packet.position.position = self.bus.position
            encoder.publish(UInt8MultiArray(data=packet.SerializeToString()))

        return camera, encoder, sample


class HardwareDemoTest(PanBusFixture):
    board_node = True

    def test_hardware_demo_requires_opt_in_and_hold(self):
        command = [
            self.root / "tools/decisions/hardware_demo",
            "--config",
            self.root
            / "config/config_preset/example/decisions_tracking_simulation.pbtxt",
            "--board-node",
            "/board",
            "--goal",
            "Keep the mug centered.",
            "--duration-seconds",
            "1",
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--enable-motion", result.stderr)
        result = subprocess.run(
            [*command, "--enable-motion"],
            capture_output=True,
            text=True,
            env=dict(os.environ, OPENAI_API_KEY="fixture"),
            timeout=15,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("hardware tracking preset in MODE_TEST", result.stderr)
        action = self.config.robot.actions.single_actions[0]
        action.actuator.sts3215_config.hold_position_on_enable = False
        with self.assertRaisesRegex(ValueError, "hold on enable"):
            pan_endpoint(self.config, "/board")

    async def test_hardware_demo_completes_goal(self):
        report, rows = await self.run_demo("stop")
        self.assertEqual(report["route"], "center_subject")
        self.assertEqual(rows[-1]["outcome"], "goal_complete")
        self.assertFalse(self.bus.torque)
        self.assertEqual(self.bus.goals, [])

    async def test_hardware_demo_stops_on_competing_command_publisher(self):
        with self.assertRaisesRegex(RuntimeError, "ambiguous ROS endpoint"):
            await self.run_demo("pan_left", interrupt=True)
        self.assertFalse(self.bus.torque)
        self.assertEqual(self.bus.goals, [2048, 1982])

    async def run_demo(self, choice, interrupt=False):
        self.node.destroy_publisher(self.pub)
        _, _, sample = self.sensor_publishers()
        self.choice = choice
        async with AsyncOpenAI(
            api_key="fixture",
            http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(self.respond)
            ),
        ) as api:
            task = asyncio.create_task(
                run_hardware(
                    self.node,
                    self.config,
                    self.prefix.rsplit("/", 1)[0],
                    api,
                    "Keep the mug centered.",
                    5,
                    asyncio.Event(),
                )
            )
            try:
                for seq in range(300):
                    if task.done():
                        return await task
                    if interrupt and self.bus.goal == 1982:
                        break
                    sample(seq, True)
                    await asyncio.sleep(0.01)
                self.assertEqual(self.bus.goal, 1982)
                self.assertTrue(self.bus.torque)
                self.node.create_publisher(self.message, self.topic, 1)
                return await asyncio.wait_for(task, 2)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_wrong_feedback_publisher_is_rejected(self):
        self.node.destroy_publisher(self.pub)
        camera, _, _ = self.sensor_publishers()
        motor = RosPanMotor(
            self.node, self.topic, self.prefix, feedback_topic=camera.topic_name
        )
        await self.until(lambda: motor._publisher.get_subscription_count() == 1)
        self.assertFalse(motor.ready())
        with self.assertRaisesRegex(RuntimeError, "endpoint"):
            await motor.enable()
        self.assertFalse(self.bus.torque)

    async def test_foreign_clock_rejected_before_motion(self):
        with patch(
            "tools.decisions.hardware_demo.local_receipt_clock",
            return_value="other-boot",
        ):
            with self.assertRaisesRegex(ValueError, "clock"):
                await self.run_demo("pan_left")
        self.assertFalse(self.bus.torque)
        self.assertEqual(self.bus.goals, [])

    async def test_routine_disable_does_not_clear_an_operator_stop(self):
        self.node.destroy_publisher(self.pub)
        motor = RosPanMotor(self.node, self.topic, self.prefix)
        await self.until(motor.ready)

        async def call(method):
            task = asyncio.create_task(method())
            await self.until(task.done)
            return await task

        for _ in range(2):
            await call(motor.enable)
            self.assertTrue(self.bus.torque)
            await call(motor.disable)
            self.assertFalse(self.bus.torque)

        estop = self.node.create_client(
            self.trigger, self.prefix.rsplit("/", 1)[0] + "/estop"
        )
        await self.until(estop.service_is_ready)
        self.assertTrue((await self.service(estop)).success)
        await call(motor.disable)
        with self.assertRaisesRegex(RuntimeError, "recovery"):
            await call(motor.enable)
        self.assertFalse(self.bus.torque)

    def test_tracking_preset_rejects_mismatched_endpoints(self):
        path = Path(self.temp.name) / "wiring.pbtxt"

        def validate():
            path.write_text(text_format.MessageToString(self.config))
            return subprocess.run(
                [self.root / "config/joshua_validate_config", "--config", path],
                capture_output=True,
                text=True,
            )

        channel = self.config.robot.boards[0].channels.add()
        channel.CopyFrom(self.config.robot.boards[0].channels[0])
        channel.index = channel.servo_bus.servo_id = 2
        valid = validate()
        self.assertEqual(valid.returncode, 0, valid.stdout)
        encoder = self.config.robot.perceptions.single_perceptions[
            1
        ].sts3215_encoder_config
        encoder.channel = 2
        bad = validate()
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("board and channel", bad.stdout)
        encoder.channel = 1
        command = self.config.robot.actions.single_actions[0].node.subscriptions[0]
        for suffix in ("speed", "torque"):
            command.topic = "pan/" + suffix
            bad = validate()
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("position command", bad.stdout)


class PanBusTest(PanBusFixture):
    async def test_live_bridge_retargets_during_motion_and_after_arrival(self):
        await self.live_bridge(retarget=True)

    async def test_live_bridge_samples_while_moving_and_stops_without_arrival(self):
        await self.live_bridge(retarget=False)

    async def live_bridge(self, retarget):
        self.node.destroy_publisher(self.pub)
        motor = RosPanMotor(self.node, self.topic, self.prefix)
        await self.until(motor.ready)
        trace = dict(
            run="async-pan",
            start_ns=time.monotonic_ns(),
            host_clock_id="fixture",
            camera_source="camera",
            joint_source="encoder",
            goal="Center the mug.",
            capability="center_subject",
        )
        tracker = LivePanBridge(self.config, trace, motor)
        self.choice = "pan_left"
        tracker.sample_period_ns = 10_000_000
        camera, encoder, sample = self.sensor_publishers()
        subscribe_pan_inputs(
            self.node, self.config, tracker.receive_frame, tracker.position
        )
        await self.until(
            lambda: all(pub.get_subscription_count() == 1 for pub in (camera, encoder))
        )

        async with AsyncOpenAI(
            api_key="fixture",
            http_client=httpx2.AsyncClient(
                transport=httpx2.MockTransport(self.respond)
            ),
        ) as api:
            task = asyncio.create_task(tracker.run(api))
            try:
                await self.until(lambda: tracker.session is not None)
                sample(1)
                await self.until(lambda: tracker.latest is not None)
                sample(1, True)
                await self.until(lambda: "enabled_ns" in tracker.rows.get(1, {}))
                self.assertEqual(self.bus.goal, 2048)
                sample(2)
                await self.until(lambda: self.bus.goal == 1982)
                self.assertTrue(self.bus.torque)
                self.choice = None
                for seq in range(3, 7):
                    await asyncio.sleep(0.01)
                    self.bus.advance(2)
                    sample(seq)
                    await self.until(lambda: tracker.latest.id.sequence == seq)
                if retarget:
                    self.choice = "pan_left"
                    sample(2, True)
                    await self.until(lambda: self.bus.goal == 1974)
                    self.assertEqual(tracker.rows[1]["motor_status"], "superseded")
                    self.bus.advance(100)
                    sample(7)
                    await self.until(
                        lambda: tracker.rows[2]["motor_status"] == "reached"
                    )
                    self.assertTrue(self.bus.torque)
                    self.assertEqual(self.bus.torque_writes, [False, True])
                    await asyncio.sleep(0.012)
                    self.choice = "near_right"
                    sample(8)
                    await self.until(lambda: tracker.latest.id.sequence == 8)
                    sample(3, True)
                    await self.until(lambda: self.bus.goal == 1998)
                    self.assertEqual(self.bus.goals, [2048, 1982, 1974, 1998])
                    self.assertEqual(self.bus.torque_writes, [False, True])
                    tracker.set_goal(None)
                    await self.until(lambda: not self.bus.torque)
                    self.assertEqual(self.bus.torque_writes, [False, True, False])
                    return
                sample(2, True)
                await self.until(self.entered.is_set)
                self.assertEqual(tracker.rows[2]["input_feedback"]["sequence"], 6)
                tracker.set_goal(None)
                await self.until(lambda: not self.bus.torque)
                for _ in range(5):
                    self.ros.spin_once(self.node, timeout_sec=0)
                    await asyncio.sleep(0.005)
                self.assertEqual(self.bus.goals, [2048, 1982])
                self.assertEqual(self.bus.advance(100), 2040)
                self.assertEqual(tracker.rows[1]["motor_status"], "cancelled")
            finally:
                self.release.set()
                task.cancel()
                await self.until(task.done)
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_calibrated_tracking_and_operator_stop(self):
        async with self.tracking_session() as session:
            for seq, choice in enumerate(("hold", "finished", "ask_operator")):
                self.submit(session, seq, choice)
                result = await asyncio.wait_for(self.result.get(), 2)
                self.assertIsInstance(result.outcome, NoCommand)
            self.assertEqual(self.checked, [])
            for seq, choice, tick in [
                (3, "fine_left", 2032),
                (4, "fine_right", 2064),
                (5, "half_left", 2015),
                (6, "half_right", 2081),
                (10, "pan_left", 1983),
                (11, "pan_right", 2113),
            ]:
                self.submit(session, seq, choice)
                result = await asyncio.wait_for(self.result.get(), 2)
                self.assertEqual(self.checked[-1], tick)
                await self.until(lambda: self.bus.goals and self.bus.goals[-1] == tick)
            self.assertEqual(self.bus.goals, [2048, 2032, 2064, 2015, 2081, 1983, 2113])
            self.check_admission(result)
            self.assertEqual(self.bus.advance(8), 2056)
            self.submit(session, 12, None)
            await asyncio.wait_for(self.entered.wait(), 2)
            self.assertNotEqual(self.bus.position, self.bus.goals[-1])
            await self.stop_session(session)
            stopped = await asyncio.wait_for(self.result.get(), 2)
            self.assertEqual(stopped.outcome, NoCommand.INACTIVE)
            self.assertEqual(self.bus.advance(100), 2056)
            self.assertEqual(self.bus.torque_writes, [False, True, False])
        self.assertEqual(self.bus.goals, [2048, 2032, 2064, 2015, 2081, 1983, 2113])
        self.assertEqual(len(self.checked), 6)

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

    async def test_narrower_servo_range_rejects_enable_even_at_center(self):
        self.bus.limits = (int(self.actuator.operational_lower_limit) + 1, 4095)
        self.assertFalse((await self.service(self.enable)).success)
        self.assertEqual(self.bus.goals, [])
        self.assertNotIn(True, self.bus.torque_writes)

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
            self.submit(session, 0, None)
            await asyncio.wait_for(self.entered.wait(), 2)
            self.bus.reject_disable = True
            with self.assertRaisesRegex(RuntimeError, "Pan stop failed"):
                await self.stop_session(session)
            stopped = await asyncio.wait_for(self.result.get(), 2)
            self.assertEqual(stopped.outcome, NoCommand.INACTIVE)
        self.assertTrue(self.bus.torque)
        self.assertEqual(self.checked, [])
        self.assertEqual(self.bus.goals, [2048])

    def check_admission(self, result):
        now = self.feedback.received_monotonic_ns

        def tick(candidate=result, latest=self.feedback, at=now):
            return verified_pan_tick(
                self.settings, self.actuator, self.request, candidate, latest, at
            )

        for candidate in (
            replace(result, request_id=replace(self.request.id, generation=2)),
            replace(result, samples=()),
            replace(result, choice="pan_left"),
            replace(result, choice=None),
        ):
            self.assertIsNone(tick(candidate))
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
