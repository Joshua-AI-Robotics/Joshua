import copy
import math
import os
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Callable

from google.protobuf import text_format
from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.named_action_policy import (
    ChoiceAnswer,
    EvidenceSample,
    MeasuredPosition,
    MeasuredTarget,
    NoCommand,
    PolicyRequest,
    PolicyResult,
    RequestId,
    Rgb8,
    SampleId,
    bind_question,
    map_answer,
    sample_ids,
)
from ai.inference.proto.named_action_policy_pb2 import NamedActionPolicy
from ai.inference.types import ActionCommand, ChannelRole, Observation
from ai.models.random_noise.adapter import RandomNoiseAdapter
from config.proto.config_pb2 import Config


def evaluate_choice(
    policy: NamedActionPolicy,
    request: PolicyRequest,
    provider: Callable[[NamedActionPolicy.Question, PolicyRequest], ChoiceAnswer],
) -> PolicyResult:
    question = bind_question(policy, request)
    outcome = (
        question
        if isinstance(question, NoCommand)
        else map_answer(
            policy, request, question, provider(copy.deepcopy(question), request)
        )
    )
    return PolicyResult(request.id, sample_ids(request), outcome)


class NamedActionPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
        fixture = root / "ai/inference/testdata/rotary_gripper.pbtxt"
        subprocess.run(
            [root / "config/joshua_validate_config", "--config", fixture], check=True
        )
        cls.policy = text_format.Parse(
            fixture.read_text(), Config()
        ).ai.action_policy.named

    def setUp(self):
        self.measured = MeasuredPosition(
            "gripper_hinge",
            SampleId("encoder", 3, 8),
            0.5,
            NamedActionPolicy.Joint.RADIANS,
        )
        self.request = PolicyRequest(
            1,
            RequestId("run1", "configA", 2, 12),
            "grasp",
            (
                EvidenceSample(
                    "workpiece", SampleId("camera", 0, 2), Rgb8(1, 1, b"rgb")
                ),
                EvidenceSample(
                    "instruction", SampleId("operator", 0, 5), "Grasp the part"
                ),
                EvidenceSample(
                    "inspection", SampleId("detector", 1, 9), '{"present": true}'
                ),
            ),
            self.measured,
        )

    def replay(self, label, request=None):
        return evaluate_choice(
            self.policy,
            request or self.request,
            lambda q, req: ChoiceAnswer(req.id, q.id, label),
        )

    def test_measured_position_must_be_inside_the_action_range(self):
        request = replace(self.request, action_range_rad=(0.4, 0.6))
        for value in (0.39, 0.4, 0.6, 0.61):
            with self.subTest(value=value):
                measured = replace(self.measured, value=value)
                bound = bind_question(self.policy, replace(request, measured=measured))
                if 0.4 <= value <= 0.6:
                    self.assertEqual(bound.id, request.question_id)
                else:
                    self.assertEqual(bound, NoCommand.INVALID_MEASURED_POSITION)

    def test_measured_targets_require_opt_in_and_cannot_override_policy(self):
        policy = copy.deepcopy(self.policy)
        question = next(q for q in policy.questions if q.id == self.request.question_id)
        question.tracking.max_sample_skew_ms = 10
        target = MeasuredTarget("align", 0.55, "Align the workpiece")
        request = replace(
            self.request,
            measured_targets=(target,),
            action_range_rad=(0.4, 0.6),
            evidence=tuple(
                replace(s, received_monotonic_ns=5) for s in self.request.evidence
            ),
            measured=replace(self.measured, received_monotonic_ns=5),
        )
        self.assertEqual(bind_question(policy, request), NoCommand.INVALID_EVIDENCE)
        question.operator_goal.allow_measured_targets = True
        bound = bind_question(policy, request)
        self.assertEqual(bound.choices[-1].position, 0.55)
        self.assertNotIn("align", [c.label for c in question.choices])
        for invalid in (
            replace(target, label="close"),
            replace(target, position=float("nan")),
            replace(target, position=0.7),
            replace(target, label=""),
        ):
            self.assertEqual(
                bind_question(policy, replace(request, measured_targets=(invalid,))),
                NoCommand.INVALID_EVIDENCE,
            )

    def test_tracking_zones_project_from_the_sample_and_cannot_reverse(self):
        policy = copy.deepcopy(self.policy)
        question = next(q for q in policy.questions if q.id == self.request.question_id)
        question.tracking.max_sample_skew_ms = 10
        request = replace(
            self.request,
            tracking_focal_widths=1.08,
            action_range_rad=(0.35, 0.65),
            evidence=tuple(
                replace(s, received_monotonic_ns=5) for s in self.request.evidence
            ),
            measured=replace(self.measured, received_monotonic_ns=5),
        )
        self.assertEqual(bind_question(policy, request), NoCommand.INVALID_EVIDENCE)
        question.operator_goal.directional_tracking = True
        bound = bind_question(policy, request)
        question.tracking.horizontal_focal_length_widths = 1.08
        self.assertEqual(bind_question(policy, request).choices, bound.choices)
        self.assertEqual(
            bind_question(policy, replace(request, tracking_focal_widths=0.1)),
            NoCommand.INVALID_EVIDENCE,
        )

        def answer(label, latest):
            return map_answer(
                policy,
                request,
                bound,
                ChoiceAnswer(request.id, question.id, label),
                latest=replace(
                    request.measured, id=SampleId("encoder", 3, 9), value=latest
                ),
                now_ns=6,
                max_age_ns=10,
            )

        for side, sign in (("left", -1), ("right", 1)):
            for zone, offset in (("near", 0.04), ("pan", 0.11), ("far", 0.25)):
                label = f"{zone}_{side}"
                delta = min(0.15, math.atan(offset / 1.08))
                self.assertAlmostEqual(
                    answer(label, 0.5 + sign * 0.01).position, 0.5 + sign * delta
                )
                self.assertEqual(answer(label, 0.5 + sign * 0.15), NoCommand.NO_COMMAND)
        self.assertEqual(answer("hold", 0.5), NoCommand.NO_COMMAND)
        self.assertEqual(answer("stop", 0.5), NoCommand.GOAL_COMPLETE)
        self.assertEqual(answer("fine_left", 0.5), NoCommand.UNKNOWN_CHOICE)
        for focal in (0, -1, float("nan"), float("inf"), True):
            self.assertEqual(
                bind_question(policy, replace(request, tracking_focal_widths=focal)),
                NoCommand.INVALID_EVIDENCE,
            )
        for edge, side in ((0.35, "left"), (0.65, "right")):
            at_limit = replace(request, measured=replace(request.measured, value=edge))
            choices = bind_question(policy, at_limit).choices
            for choice in choices:
                if choice.label.endswith(side):
                    self.assertTrue(choice.HasField("no_command"))
        injected = replace(
            request, measured_targets=(MeasuredTarget("pan_left", 0.4, "left"),)
        )
        self.assertEqual(bind_question(policy, injected), NoCommand.INVALID_EVIDENCE)

    def test_non_head_replay(self):
        sink = []
        for i, label in enumerate(("close", "hold", "open")):
            request = replace(self.request, id=replace(self.request.id, sequence=i))
            result = self.replay(label, request)
            self.assertEqual(result.request_id, request.id)
            self.assertEqual(
                result.samples,
                tuple(e.id for e in request.evidence) + (self.measured.id,),
            )
            if isinstance(result.outcome, JointCommand):
                sink.append(result.outcome)
            else:
                self.assertEqual(result.outcome, "no_command")
        self.assertEqual(
            sink,
            [
                JointCommand(
                    joint_name="gripper_hinge",
                    position=value,
                    position_encoding=JointCommand.POSITION_SI,
                )
                for value in (0.375, 1.0)
            ],
        )

    def test_absolute_question_uses_only_its_declared_inputs(self):
        request = replace(
            self.request,
            question_id="park",
            evidence=(self.request.evidence[1],),
            measured=None,
        )
        result = self.replay("park", request)
        self.assertEqual(result.samples, (request.evidence[0].id,))
        self.assertEqual(
            result.outcome,
            JointCommand(
                joint_name="gripper_hinge",
                position=0.0,
                position_encoding=JointCommand.POSITION_SI,
            ),
        )

    def test_legacy_adapter_keeps_scalar_output(self):
        config = Config()
        model = config.ai.models.single_models.add()
        model.node.publishers.add()
        model.node.subscriptions.add()
        model.random_noise_config.output_size = 1
        model.random_noise_config.output_ranges.add(low=0.0, high=1.0)
        adapter = RandomNoiseAdapter(model, config)
        adapter.validate()
        self.assertFalse(adapter.spec().HasField("named_action_policy"))
        sample = Observation(0, "input", ChannelRole.SCALAR, 0.5, 0)
        for _ in range(adapter.BUFFER_TRIGGER - 1):
            self.assertIsNone(adapter.on_observation(sample))
        (command,) = adapter.on_observation(sample)
        self.assertIsInstance(command, ActionCommand)
        self.assertEqual(command.publisher_index, 0)
        self.assertFalse(command.normalized)
        self.assertTrue(0 <= command.value <= 1)

    def test_rejects_invalid_evidence_before_calling_provider(self):
        original = self.request.evidence
        for index, payload in (
            (0, Rgb8(1, 1, b"r")),
            (0, Rgb8(0, 1, b"")),
            (0, "rgb"),
            (1, " "),
            (2, "{"),
            (2, '{"bad": NaN}'),
            (2, "[1e999]"),
        ):
            evidence = list(original)
            evidence[index] = replace(evidence[index], payload=payload)
            with self.subTest(index=index, payload=payload):
                self.assert_rejected(
                    replace(self.request, evidence=tuple(evidence)), "invalid_evidence"
                )

    def assert_rejected(self, request, reason):
        def unexpected(*args):
            self.fail("invalid input reached the provider")

        self.assertEqual(
            evaluate_choice(self.policy, request, unexpected).outcome, reason
        )

    def test_input_binding(self):
        evidence = self.request.evidence
        for inputs in (
            evidence[1:],
            (evidence[0], evidence[0], evidence[2]),
            (*evidence, evidence[0]),
        ):
            self.assert_rejected(
                replace(self.request, evidence=inputs), "invalid_inputs"
            )
        self.assert_rejected(
            replace(self.request, question_id="other"), "unknown_question"
        )
        self.assert_rejected(replace(self.request, version=2), "incompatible_version")
        self.assert_rejected(
            replace(self.request, id=replace(self.request.id, run="")),
            "invalid_request_identity",
        )
        invalid = replace(evidence[0], id=SampleId("", 0, 0))
        self.assert_rejected(
            replace(self.request, evidence=(invalid, *evidence[1:])),
            "invalid_sample_identity",
        )

    def test_answer_must_match_request_question_and_choices(self):
        for answer in (
            ChoiceAnswer(replace(self.request.id, generation=1), "grasp", "close"),
            ChoiceAnswer(self.request.id, "unknown", "close"),
            None,
        ):
            with self.subTest(answer=answer):
                result = evaluate_choice(self.policy, self.request, lambda q, r: answer)
                self.assertEqual(result.outcome, "mismatched_answer")
        self.assertEqual(self.replay("unexpected").outcome, "unknown_choice")

    def test_provider_edits_do_not_change_the_configured_choice(self):
        def provider(question, request):
            next(c for c in question.choices if c.label == "close").position = 1.0
            return ChoiceAnswer(request.id, question.id, "close")

        original = self.policy.SerializeToString()
        result = evaluate_choice(self.policy, self.request, provider)
        self.assertEqual(result.outcome.position, 0.375)
        self.assertEqual(self.policy.SerializeToString(), original)

    def test_position_mapping(self):
        self.assert_rejected(
            replace(self.request, measured=None), "missing_measured_position"
        )
        for measured in (
            replace(self.measured, joint_name="other"),
            replace(self.measured, unit=0),
            replace(self.measured, value=float("nan")),
            replace(self.measured, value=1.1),
        ):
            self.assert_rejected(
                replace(self.request, measured=measured), "invalid_measured_position"
            )
        for measured, expected in ((0.125, 0.0), (0.0, "target_out_of_bounds")):
            request = replace(
                self.request, measured=replace(self.measured, value=measured)
            )
            outcome = self.replay("close", request).outcome
            if isinstance(outcome, JointCommand):
                self.assertTrue(outcome.HasField("position"))
                outcome = outcome.position
            self.assertEqual(outcome, expected)


if __name__ == "__main__":
    unittest.main()
