import asyncio
import json
import unittest
from unittest.mock import patch

import httpx2
import numpy as np
from openai import AsyncOpenAI
from PIL import Image
from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.manifest import repo_root
from ai.inference.motor_policy import NoCommand, PolicyResult, RequestId
from ai.inference.policy_session import Evaluation, PolicyEvent
from config.proto.config_pb2 import General
from simulation.mujoco.engine import MuJoCoEngine
from tools.decisions.pan_tracking import load_tracking_config
from tools.decisions.simulation_chat import SimulationGoalSession, simulation_chat
from tools.decisions.tracking_replay import run_demo


class PanMotionTest(unittest.TestCase):
    def setUp(self):
        config = load_tracking_config(
            repo_root()
            / "config/config_preset/example/decisions_tracking_simulation.pbtxt"
        )
        self.engine = MuJoCoEngine(config.simulation)
        self.addCleanup(self.engine.close)
        self.runner = SimulationGoalSession(config, self.engine)
        self.runner.set_goal("Center the mug.")

    def decide(self, action):
        runner = self.runner
        seq = len(runner.rows) + 1
        identity = RequestId(runner.trace["run"], runner.config_id, 0, seq)
        row = runner.rows[seq] = dict(
            command_rad=None, goal_revision=runner.goal_revision
        )
        if isinstance(action, NoCommand):
            outcome = action
        else:
            outcome = JointCommand(position=self.engine.get_qpos(runner.joint) + action)
        result = PolicyResult(identity, (), outcome)
        if not isinstance(outcome, NoCommand):
            runner.dispatch(result)
        runner.record(
            PolicyEvent(
                "result",
                identity,
                runner.question.id,
                (),
                runner.now(),
                0,
                Evaluation(result, {}),
            )
        )
        return row

    def advance(self, steps):
        for _ in range(steps):
            self.runner.step()
        return self.engine.data.ctrl[self.runner.actuator]

    def test_body_midline_ignores_handles_and_tracks_inside_the_silhouette(self):
        for x, action in (
            (60, "pan_left"),
            (108, "half_left"),
            (114, "fine_left"),
            (116, "fine_left"),
            (117, "hold"),
            (120, "hold"),
            (123, "hold"),
            (124, "fine_right"),
            (126, "fine_right"),
            (132, "half_right"),
            (175, "pan_right"),
        ):
            for handle in (-1, 1):
                with self.subTest(x=x, handle=handle):
                    image = Image.new("RGB", (240, 80))
                    image.paste("red", (x - 20, 10, x + 20, 70))
                    edge = x + handle * 20
                    outer = x + handle * 35
                    image.paste("red", (min(edge, outer), 30, max(edge, outer), 50))
                    self.assertIn(
                        f'"red": "{action}"', self.runner.describe_frame(image)
                    )

    def test_hints_exclude_steps_beyond_current_joint_limits(self):
        image = Image.new("RGB", (240, 80))
        image.paste("blue", (175, 10, 215, 70))
        for i, (position, expected) in enumerate(
            (
                (0, "center_blue"),
                (0.44, "half_right"),
                (0.46, "fine_right"),
                (0.49, "hold"),
            ),
            1,
        ):
            packet = self.runner.packet(i, "joint_source", "rad", self.runner.now())
            packet.position.position = position
            self.runner.position(packet)
            self.assertIn(f'"blue": "{expected}"', self.runner.describe_frame(image))

    def test_separate_regions_do_not_create_a_false_midpoint(self):
        image = Image.new("RGB", (240, 80))
        image.paste("blue", (25, 10, 55, 70))
        image.paste("blue", (185, 10, 215, 70))
        summary = self.runner.describe_frame(image)
        self.assertTrue(summary.endswith("{}"), summary)

    def test_pan_renews_without_a_jump_and_slows_only_on_reversal(self):
        first = self.decide(0.1)
        self.assertAlmostEqual(first["pan_velocity_rad_s"], 0.4)
        self.assertAlmostEqual(self.advance(10), 0.04)
        self.assertGreater(self.engine.get_qpos("pan"), 0)
        self.decide(0.1)
        self.assertAlmostEqual(self.advance(1), 0.044)
        self.advance(10)
        position = self.engine.get_qpos("pan")
        correction = self.decide(-0.1)
        self.assertAlmostEqual(correction["pan_velocity_rad_s"], -0.2)
        self.assertAlmostEqual(self.advance(10), position - 0.02)
        self.assertAlmostEqual(self.advance(90), position - 0.05)
        renewed = self.decide(-0.1)
        self.assertAlmostEqual(renewed["pan_velocity_rad_s"], -0.4)
        self.assertAlmostEqual(self.advance(100), renewed["command_rad"])

    def test_large_offset_keeps_the_full_step_speed(self):
        row = self.decide(-0.3)
        self.assertAlmostEqual(row["pan_velocity_rad_s"], -0.4)
        self.assertAlmostEqual(self.advance(25), -0.1)
        self.assertAlmostEqual(self.advance(60), -0.3)

    def test_late_second_pan_crosses_subject_then_half_step_recenters(self):
        bearing = 0.145
        self.decide(0.1)
        self.advance(20)
        self.assertGreater(bearing - self.engine.get_qpos("pan"), 0.05)
        self.advance(30)
        self.decide(0.1)
        self.advance(80)
        self.assertGreater(self.engine.get_qpos("pan"), bearing)
        self.decide(-0.1)
        self.advance(80)
        self.assertAlmostEqual(self.engine.get_qpos("pan"), bearing, delta=0.01)

    def test_only_rejections_preserve_reversal_history(self):
        for reason in (
            NoCommand.NO_COMMAND,
            NoCommand.LOW_CONFIDENCE,
            NoCommand.EXPIRED,
            NoCommand.FEEDBACK_MOVED,
            "replace",
            "stop",
        ):
            with self.subTest(reason=reason):
                self.runner.set_goal("Center the mug.")
                self.decide(0.1)
                self.advance(15)
                position = self.engine.get_qpos("pan")
                if isinstance(reason, NoCommand):
                    self.decide(reason)
                else:
                    self.runner.set_goal(
                        None if reason == "stop" else "Frame the mug on the left."
                    )
                self.assertAlmostEqual(self.advance(80), position)
                self.runner.set_goal("Center the mug.")
                rejected = (
                    isinstance(reason, NoCommand) and reason != NoCommand.NO_COMMAND
                )
                self.assertAlmostEqual(
                    self.decide(-0.1)["pan_velocity_rad_s"], -0.2 if rejected else -0.4
                )
                self.runner.set_goal(None)


class TrackingSimulationTest(unittest.IsolatedAsyncioTestCase):
    async def test_chat_observes_then_executes_one_step_on_the_simulated_joint(self):
        root = repo_root()
        presets = root / "config/config_preset/example"
        with self.assertRaisesRegex(ValueError, "hardware-free"):
            simulation_chat(
                load_tracking_config(presets / "decisions_tracking_hardware.pbtxt")
            )
        config = load_tracking_config(presets / "decisions_tracking_simulation.pbtxt")
        goals = simulation_chat(config)
        answers = []
        trace = json.loads((root / "tools/decisions/tracking_trace.json").read_text())

        def answer(request):
            body = json.loads(request.content)
            answers.append(body)
            choice = "pan_left"
            result = dict(trace["events"][3]["answer"], choice=choice)
            result["probabilities"] = [
                {"value": v["value"], "probability": float(v["value"] == choice)}
                for v in body["questions"][0]["choices"]
            ]
            return httpx2.Response(
                200, json={"model": goals.model, "answers": [result]}
            )

        pixels = np.zeros((320, 480, 3), dtype=np.uint8)
        pixels[100:220, 188:268, 0] = 255
        async with AsyncOpenAI(
            api_key="fixture",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(answer)),
        ) as api:
            with patch.object(
                MuJoCoEngine,
                "render",
                return_value=pixels,
            ):
                try:
                    _, metadata = await asyncio.wait_for(
                        goals.observe(api, lambda: True), 3
                    )
                    self.assertEqual(metadata["joint"], "pan")
                    self.assertFalse(answers)
                    await goals.start_goal(
                        "One step left", {}, api, lambda: True, single_step=True
                    )
                    runner = goals.session
                    await asyncio.wait_for(runner.changed.wait(), 3)
                    self.assertEqual(runner.last_goal_outcome, "single_step_finished")

                    async def wait_for_motion():
                        while runner.latest.value >= -0.001:
                            await asyncio.sleep(0.01)

                    await asyncio.wait_for(wait_for_motion(), 2)
                    self.assertEqual(len(answers), 1)
                    evidence = answers[0]["input"][0]["content"]
                    self.assertIn('"red": "fine_left"', evidence[-1]["text"])
                    self.assertAlmostEqual(runner.rows[1]["command_rad"], -0.1)
                finally:
                    await goals.close()

    async def test_bounded_steps_can_center_or_reframe_the_same_mug(self):
        root = repo_root()
        config = load_tracking_config(
            root / "config/config_preset/example/decisions_tracking_simulation.pbtxt"
        )
        self.assertEqual(config.general.operation_mode, General.MODE_SIMULATION)
        self.assertFalse(config.HasField("robot"))
        engine = MuJoCoEngine(config.simulation)
        self.addCleanup(engine.close)
        (model,) = config.ai.models.single_models
        (question,) = model.decisions_config.policy.questions
        joint = question.joint_name
        camera = engine.data.camera(config.simulation.offscreen.camera_name)
        mug = engine.data.body("red_mug")
        viewport = config.simulation.offscreen
        vertical_fov = np.deg2rad(engine.model.camera(viewport.camera_name).fovy.item())
        focal_length_widths = viewport.height / (
            2 * viewport.width * np.tan(vertical_fov / 2)
        )

        def horizontal_offset():
            relative = camera.xmat.reshape(3, 3).T @ (mug.xpos - camera.xpos)
            return focal_length_widths * relative[0] / -relative[2]

        initial = horizontal_offset()
        self.assertLess(initial, 0)
        (actuator,) = [
            i
            for i, (joint_id, _) in enumerate(engine.model.actuator_trnid)
            if joint_id == engine.model.joint(joint).id
        ]
        for goal, choice, shift, closer in (
            ("Keep the mug centered.", "pan_left", 0.1, True),
            ("Half a step left.", "half_left", 0.05, True),
            ("Move a little toward the mug.", "fine_left", 0.025, True),
            ("Frame the mug farther to the left.", "pan_right", 0.1, False),
            ("Half a step right.", "half_right", 0.05, False),
            ("Move slightly right.", "fine_right", 0.025, False),
        ):
            with self.subTest(goal=goal):
                engine.reset()
                trace = json.loads(
                    (root / "tools/decisions/tracking_trace.json").read_text()
                )
                trace["goal"] = goal
                trace["events"] = trace["events"][:4]
                for event in trace["events"]:
                    if event["kind"] == "position":
                        event["packet"]["position"]["position"] = engine.get_qpos(joint)
                answer = trace["events"][-1]["answer"]
                answer["choice"] = choice
                for item in answer["probabilities"]:
                    item["probability"] = float(item["value"] == choice)
                (decision,) = await run_demo(config, trace, live=False)
                self.assertEqual(decision["goal"], goal)
                engine.set_ctrl(actuator, decision["command_rad"])
                engine.step(round(0.5 / engine.timestep))
                offset = horizontal_offset()
                self.assertAlmostEqual(abs(offset - initial), shift, delta=shift * 0.15)
                if closer:
                    self.assertLess(abs(offset), abs(initial))
                else:
                    self.assertLess(offset, initial)


if __name__ == "__main__":
    unittest.main()
