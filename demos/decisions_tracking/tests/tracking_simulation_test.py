import asyncio
import json
import math
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import httpx2
import numpy as np
from openai import AsyncOpenAI
from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.manifest import repo_root
from ai.inference.named_action_policy import (
    ChoiceAnswer,
    MeasuredTarget,
    NoCommand,
    PolicyResult,
    RequestId,
    map_answer,
)
from ai.inference.policy_session import Evaluation, PolicyEvent
from config.proto.config_pb2 import General
from demos.decisions_tracking.pan_policy import bind_pan_question
from demos.decisions_tracking.pan_tracking import load_tracking_config
from demos.decisions_tracking.replay.tracking_replay import run_demo
from demos.decisions_tracking.simulation.simulation_chat import (
    SimulationGoalSession,
    simulation_chat,
)
from simulation.mujoco.engine import MuJoCoEngine


class PanMotionTest(unittest.TestCase):
    def setUp(self):
        config = load_tracking_config(
            repo_root()
            / "demos/decisions_tracking/config/decisions_tracking_simulation.pbtxt"
        )
        self.engine = MuJoCoEngine(config.simulation)
        self.addCleanup(self.engine.close)
        self.runner = SimulationGoalSession(config, self.engine)
        self.runner.set_goal("Center the mug.", capability="center_subject")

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

    def frame_request(self, sequence, gray):
        runner = self.runner
        stamp = runner.now()
        position = runner.packet(sequence, "joint_source", "rad", stamp)
        position.position.position = 0
        runner.position(position)
        frame = runner.packet(sequence, "camera_source", "rgb8", stamp)
        frame.image.width = 3
        frame.image.height = 1
        frame.image.channels = 3
        frame.image.encoding = "rgb8"
        frame.image.data = bytes([gray]) * 9
        return runner.frame(Mock(), 0, frame)

    def test_zone_projection_uses_scene_calibration_for_achromatic_frames(self):
        runner = self.runner
        for sequence, gray in enumerate((0, 127, 255), 1):
            request = self.frame_request(sequence, gray)
            self.assertEqual(request.evidence[0].payload.description, "")
            self.assertEqual(request.measured_targets, ())
            bound = bind_pan_question(runner.settings.policy, request)
            choices = {c.label: c for c in bound.choices}
            self.assertAlmostEqual(
                choices["far_right"].position, np.arctan(0.25 / runner.focal_widths)
            )

    def test_tracking_zones_project_from_the_sample_and_cannot_reverse(self):
        policy = self.runner.settings.policy
        question = self.runner.question
        sample = self.frame_request(1, 127)
        request = replace(
            sample, tracking_focal_widths=1.08, action_range_rad=(-0.15, 0.15)
        )
        bound = bind_pan_question(policy, request)
        question.tracking.horizontal_focal_length_widths = 1.08
        self.assertEqual(bind_pan_question(policy, request).choices, bound.choices)
        self.assertEqual(
            bind_pan_question(policy, replace(request, tracking_focal_widths=0.1)),
            NoCommand.INVALID_EVIDENCE,
        )

        def answer(label, latest):
            return map_answer(
                policy,
                request,
                bound,
                ChoiceAnswer(request.id, question.id, label),
                latest=replace(
                    request.measured,
                    id=replace(request.measured.id, sequence=2),
                    value=latest,
                ),
                now_ns=sample.measured.received_monotonic_ns + 1,
                max_age_ns=10,
            )

        for side, sign in (("left", -1), ("right", 1)):
            for zone, offset in (("near", 0.04), ("pan", 0.11), ("far", 0.25)):
                label = f"{zone}_{side}"
                delta = min(0.15, math.atan(offset / 1.08))
                self.assertAlmostEqual(
                    answer(label, sign * 0.01).position, sign * delta
                )
                self.assertEqual(answer(label, sign * 0.15), NoCommand.NO_COMMAND)
        self.assertEqual(answer("hold", 0), NoCommand.NO_COMMAND)
        self.assertEqual(answer("stop", 0), NoCommand.GOAL_COMPLETE)
        self.assertEqual(answer("fine_left", 0), NoCommand.UNKNOWN_CHOICE)
        for focal in (0, -1, float("nan"), float("inf"), True):
            self.assertEqual(
                bind_pan_question(
                    policy, replace(request, tracking_focal_widths=focal)
                ),
                NoCommand.INVALID_EVIDENCE,
            )
        for edge, side in ((-0.15, "left"), (0.15, "right")):
            at_limit = replace(request, measured=replace(request.measured, value=edge))
            choices = bind_pan_question(policy, at_limit).choices
            for choice in choices:
                if choice.label.endswith(side):
                    self.assertTrue(choice.HasField("no_command"))
        injected = replace(
            request, measured_targets=(MeasuredTarget("pan_left", 0.4, "left"),)
        )
        self.assertEqual(
            bind_pan_question(policy, injected), NoCommand.INVALID_EVIDENCE
        )

    def test_pan_renews_smoothly_and_reverses_to_the_full_target(self):
        first = self.decide(0.1)
        self.assertAlmostEqual(first["pan_velocity_rad_s"], 0.4)
        self.assertAlmostEqual(self.advance(10), 0.04)
        self.assertGreater(self.engine.get_qpos("pan"), 0)
        self.decide(0.1)
        self.assertAlmostEqual(self.advance(1), 0.044)
        self.advance(10)
        position = self.engine.get_qpos("pan")
        correction = self.decide(-0.1)
        self.assertAlmostEqual(correction["pan_velocity_rad_s"], -0.4)
        self.assertEqual(correction["pan_target_rad"], correction["command_rad"])
        self.assertAlmostEqual(self.advance(10), position - 0.04)
        self.assertAlmostEqual(self.advance(90), position - 0.1)
        renewed = self.decide(-0.1)
        self.assertAlmostEqual(renewed["pan_velocity_rad_s"], -0.4)
        self.assertAlmostEqual(self.advance(100), renewed["command_rad"])

    def test_large_offset_keeps_the_full_step_speed(self):
        row = self.decide(-0.3)
        self.assertAlmostEqual(row["pan_velocity_rad_s"], -0.4)
        self.assertAlmostEqual(self.advance(25), -0.1)
        self.assertAlmostEqual(self.advance(60), -0.3)

    def test_measured_correction_recenters_after_crossing_the_subject(self):
        bearing = 0.145
        self.decide(0.1)
        self.advance(20)
        self.assertGreater(bearing - self.engine.get_qpos("pan"), 0.05)
        self.advance(30)
        self.decide(0.1)
        self.advance(80)
        self.assertGreater(self.engine.get_qpos("pan"), bearing)
        self.decide(bearing - self.engine.get_qpos("pan"))
        self.advance(80)
        self.assertAlmostEqual(self.engine.get_qpos("pan"), bearing, delta=0.01)

    def test_rejection_hold_or_goal_change_stops_the_ramp(self):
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
                self.assertAlmostEqual(self.decide(-0.1)["pan_velocity_rad_s"], -0.4)
                self.runner.set_goal(None)


class TrackingSimulationTest(unittest.IsolatedAsyncioTestCase):
    async def test_chat_observes_then_executes_one_step_on_the_simulated_joint(self):
        root = repo_root()
        presets = root / "demos/decisions_tracking/config"
        config = load_tracking_config(presets / "decisions_tracking_simulation.pbtxt")
        config.robot.SetInParent()
        with self.assertRaisesRegex(ValueError, "hardware-free"):
            simulation_chat(config)
        config.ClearField("robot")
        goals = simulation_chat(config)
        answers = []
        trace = json.loads(
            (root / "demos/decisions_tracking/replay/tracking_trace.json").read_text()
        )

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
                    self.assertEqual(
                        [part["type"] for part in evidence],
                        ["input_json", "input_text", "input_image"],
                    )
                    self.assertAlmostEqual(runner.rows[1]["command_rad"], -0.1)
                finally:
                    await goals.close()

    async def test_bounded_steps_can_center_or_reframe_the_same_mug(self):
        root = repo_root()
        config = load_tracking_config(
            root / "demos/decisions_tracking/config/decisions_tracking_simulation.pbtxt"
        )
        self.assertEqual(config.general.operation_mode, General.MODE_SIMULATION)
        self.assertFalse(config.HasField("robot"))
        engine = MuJoCoEngine(config.simulation)
        self.addCleanup(engine.close)
        (model,) = config.ai.models.single_models
        (question,) = model.openai_decisions_config.policy.questions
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
                    (
                        root / "demos/decisions_tracking/replay/tracking_trace.json"
                    ).read_text()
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
