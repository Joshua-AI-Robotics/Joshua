from __future__ import annotations

import json
import math
from dataclasses import dataclass
from enum import Enum

from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.proto.motor_policy_pb2 import MotorPolicy


@dataclass(frozen=True)
class RequestId:
    run: str
    config: str
    generation: int
    sequence: int


@dataclass(frozen=True)
class SampleId:
    source: str
    generation: int
    sequence: int


@dataclass(frozen=True)
class Rgb8:
    width: int
    height: int
    pixels: bytes
    description: str = ""


@dataclass(frozen=True)
class EvidenceSample:
    name: str
    id: SampleId
    payload: str | Rgb8
    received_monotonic_ns: int | None = None


@dataclass(frozen=True)
class MeasuredPosition:
    joint_name: str
    id: SampleId
    value: float
    unit: int
    received_monotonic_ns: int | None = None


@dataclass(frozen=True)
class MeasuredTarget:
    label: str
    position: float
    description: str


@dataclass(frozen=True)
class PolicyRequest:
    version: int
    id: RequestId
    question_id: str
    evidence: tuple[EvidenceSample, ...]
    measured: MeasuredPosition | None = None
    action_range_rad: tuple[float, float] | None = None
    measured_targets: tuple[MeasuredTarget, ...] = ()


@dataclass(frozen=True)
class ChoiceAnswer:
    request_id: RequestId
    question_id: str
    label: str


class NoCommand(str, Enum):
    INCOMPATIBLE_VERSION = "incompatible_version"
    INVALID_REQUEST_IDENTITY = "invalid_request_identity"
    INVALID_SAMPLE_IDENTITY = "invalid_sample_identity"
    UNKNOWN_QUESTION = "unknown_question"
    INVALID_INPUTS = "invalid_inputs"
    INVALID_EVIDENCE = "invalid_evidence"
    INVALID_MEASURED_POSITION = "invalid_measured_position"
    MISSING_MEASURED_POSITION = "missing_measured_position"
    MISMATCHED_ANSWER = "mismatched_answer"
    UNKNOWN_CHOICE = "unknown_choice"
    REFUSED = "refused"
    LOW_CONFIDENCE = "low_confidence"
    MALFORMED_RESPONSE = "malformed_response"
    PROVIDER_FAILED = "provider_failed"
    RECORDER_FAILED = "recorder_failed"
    DISPATCH_FAILED = "dispatch_failed"
    RATE_LIMITED = "rate_limited"
    EXPIRED = "expired"
    DUPLICATE = "duplicate"
    INACTIVE = "inactive"
    WRONG_SESSION = "wrong_session"
    WRONG_SOURCE = "wrong_source"
    SUPERSEDED = "superseded"
    NO_COMMAND = "no_command"
    MISALIGNED = "misaligned"
    FEEDBACK_MOVED = "feedback_moved"
    GOAL_COMPLETE = "goal_complete"
    CLARIFICATION_REQUIRED = "clarification_required"
    TARGET_OUT_OF_BOUNDS = "target_out_of_bounds"


@dataclass(frozen=True)
class PolicyResult:
    request_id: RequestId
    samples: tuple[SampleId, ...]
    outcome: JointCommand | NoCommand
    expires_monotonic_ns: int | None = None
    choice: str | None = None


def _counter(value: int) -> bool:
    return type(value) is int and value >= 0


def _valid_sample_id(sample: SampleId) -> bool:
    return (
        bool(sample.source)
        and _counter(sample.generation)
        and _counter(sample.sequence)
    )


def _finite_json_number(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("nonfinite JSON number")
    return value


def _valid_payload(kind: int, payload: str | Rgb8) -> bool:
    if kind == MotorPolicy.Evidence.RGB8:
        return (
            isinstance(payload, Rgb8)
            and type(payload.width) is int
            and type(payload.height) is int
            and payload.width > 0
            and payload.height > 0
            and isinstance(payload.description, str)
            and isinstance(payload.pixels, bytes)
            and len(payload.pixels) == payload.width * payload.height * 3
        )
    if not isinstance(payload, str) or not payload.strip():
        return False
    if kind == MotorPolicy.Evidence.TEXT:
        return True
    if kind != MotorPolicy.Evidence.JSON:
        return False
    try:
        json.loads(
            payload, parse_float=_finite_json_number, parse_constant=_finite_json_number
        )
    except (ValueError, RecursionError):
        return False
    return True


def sample_ids(request: PolicyRequest) -> tuple[SampleId, ...]:
    ids = tuple(sample.id for sample in request.evidence)
    return ids if request.measured is None else (*ids, request.measured.id)


def goal_capabilities(policy, question, action_range_rad=None, measured_rad=None):
    joint = next(j for j in policy.requirements.joints if j.name == question.joint_name)
    lower, upper = joint.minimum, joint.maximum
    if action_range_rad is not None:
        lower = max(lower, action_range_rad[0])
        upper = min(upper, action_range_rad[1])
    actions = {}
    for choice in question.choices:
        if choice.HasField("position_delta"):
            if (
                measured_rad is None
                or lower <= measured_rad + choice.position_delta <= upper
            ):
                actions[choice.label] = {"step_rad": choice.position_delta}
        elif choice.HasField("position"):
            if lower <= choice.position <= upper:
                actions[choice.label] = {"position_rad": choice.position}
        else:
            actions[choice.label] = {
                "motion": "none",
                "goal_effect": MotorPolicy.NoCommand.GoalEffect.Name(
                    choice.no_command.goal_effect
                ),
            }
    return {
        "observations": ["camera RGB frame", "measured joint position in radians"],
        "joint": joint.name,
        "range_rad": [lower, upper],
        "actions": actions,
    }


def question_instructions(question):
    if question.HasField("operator_goal"):
        if any(c.HasField("position") for c in question.choices):
            return (
                "For centering, identify the requested subject in the image. "
                "Use its measured centering action only if the region at the stated "
                "horizontal location matches the subject's main body. Color names "
                "are approximate. Otherwise use a step to align the body centerline. "
                "Hold when centered, missing or ambiguous. For other goals use "
                "the action that best fulfills the instruction."
            )
        return (
            "For a centering goal, identify the requested object in the image. "
            "If visible, choose its color's centering action when supplied and "
            "unambiguous. Otherwise align its main body centerline with the frame "
            "center. Hold when missing or ambiguous. For other goals, select "
            "the action that best fulfills the instruction."
        )
    return question.prompt


def bind_question(
    policy: MotorPolicy, request: PolicyRequest
) -> MotorPolicy.Question | NoCommand:
    if (
        type(request.version) is not int
        or request.version != 1
        or policy.requirements.version != request.version
    ):
        return NoCommand.INCOMPATIBLE_VERSION
    identity = request.id
    if (
        not identity.run
        or not identity.config
        or not _counter(identity.generation)
        or not _counter(identity.sequence)
    ):
        return NoCommand.INVALID_REQUEST_IDENTITY
    if not all(_valid_sample_id(sample) for sample in sample_ids(request)):
        return NoCommand.INVALID_SAMPLE_IDENTITY

    question = next((q for q in policy.questions if q.id == request.question_id), None)
    if question is None:
        return NoCommand.UNKNOWN_QUESTION
    kinds = {source.name: source.kind for source in policy.requirements.evidence}
    names = [sample.name for sample in request.evidence]
    if len(names) != len(question.inputs) or set(names) != set(question.inputs):
        return NoCommand.INVALID_INPUTS
    if not all(_valid_payload(kinds[s.name], s.payload) for s in request.evidence):
        return NoCommand.INVALID_EVIDENCE

    joint = next(j for j in policy.requirements.joints if j.name == question.joint_name)
    measured = request.measured
    if measured is not None:
        if (
            measured.joint_name != joint.name
            or measured.unit != joint.unit
            or type(measured.value) not in (int, float)
            or not joint.minimum <= measured.value <= joint.maximum
        ):
            return NoCommand.INVALID_MEASURED_POSITION
    if measured is None and any(c.HasField("position_delta") for c in question.choices):
        return NoCommand.MISSING_MEASURED_POSITION

    if question.HasField("tracking"):
        if measured is None:
            return NoCommand.MISSING_MEASURED_POSITION
        stamps = [s.received_monotonic_ns for s in (*request.evidence, measured)]
        if not all(_counter(stamp) for stamp in stamps):
            return NoCommand.INVALID_EVIDENCE
        if max(stamps) - min(stamps) > question.tracking.max_sample_skew_ms * 1_000_000:
            return NoCommand.MISALIGNED
    if request.measured_targets:
        if (
            not question.operator_goal.allow_measured_targets
            or not question.HasField("tracking")
            or len(request.measured_targets) + len(question.choices) > 255
        ):
            return NoCommand.INVALID_EVIDENCE
        labels = {choice.label for choice in question.choices}
        bound = MotorPolicy.Question()
        bound.CopyFrom(question)
        for target in request.measured_targets:
            if (
                not isinstance(target, MeasuredTarget)
                or not isinstance(target.label, str)
                or not target.label.strip()
                or target.label in labels
                or not isinstance(target.description, str)
                or not target.description.strip()
                or type(target.position) not in (int, float)
                or not joint.minimum <= target.position <= joint.maximum
                or (
                    request.action_range_rad is not None
                    and not request.action_range_rad[0]
                    <= target.position
                    <= request.action_range_rad[1]
                )
            ):
                return NoCommand.INVALID_EVIDENCE
            labels.add(target.label)
            bound.choices.add(
                label=target.label,
                position=target.position,
                description=target.description,
            )
        return bound
    return question


def map_answer(
    policy: MotorPolicy,
    request: PolicyRequest,
    question: MotorPolicy.Question,
    answer: ChoiceAnswer,
    *,
    latest: MeasuredPosition | None = None,
    now_ns: int | None = None,
    max_age_ns: int | None = None,
) -> JointCommand | NoCommand:
    if (
        not isinstance(answer, ChoiceAnswer)
        or answer.request_id != request.id
        or answer.question_id != question.id
    ):
        return NoCommand.MISMATCHED_ANSWER
    choice = next((c for c in question.choices if c.label == answer.label), None)
    if choice is None:
        return NoCommand.UNKNOWN_CHOICE
    joint = next(j for j in policy.requirements.joints if j.name == question.joint_name)
    measured = request.measured
    if question.HasField("tracking"):
        if measured is None or latest is None:
            return NoCommand.MISSING_MEASURED_POSITION
        if (
            latest.joint_name != joint.name
            or latest.unit != joint.unit
            or latest.id.source != measured.id.source
            or latest.id.generation != measured.id.generation
        ):
            return NoCommand.WRONG_SOURCE
        if (
            not _valid_sample_id(latest.id)
            or latest.id.sequence < measured.id.sequence
            or (latest.id == measured.id and latest != measured)
            or not _counter(latest.received_monotonic_ns)
            or latest.received_monotonic_ns < measured.received_monotonic_ns
            or type(latest.value) not in (int, float)
            or not joint.minimum <= latest.value <= joint.maximum
        ):
            return NoCommand.INVALID_MEASURED_POSITION
        if (
            now_ns is None
            or max_age_ns is None
            or not 0 <= now_ns - latest.received_monotonic_ns < max_age_ns
        ):
            return NoCommand.EXPIRED
        if (
            question.tracking.HasField("max_displacement_rad")
            and abs(latest.value - measured.value)
            > question.tracking.max_displacement_rad
        ):
            return NoCommand.FEEDBACK_MOVED
        measured = latest
    if choice.HasField("no_command"):
        if choice.no_command.goal_effect == MotorPolicy.NoCommand.COMPLETE_GOAL:
            return NoCommand.GOAL_COMPLETE
        if choice.no_command.goal_effect == MotorPolicy.NoCommand.ASK_OPERATOR:
            return NoCommand.CLARIFICATION_REQUIRED
        return NoCommand.NO_COMMAND
    if choice.HasField("position_delta"):
        target = measured.value + choice.position_delta
    else:
        target = choice.position
    if (
        request.action_range_rad is not None
        and not request.action_range_rad[0] <= target <= request.action_range_rad[1]
    ):
        return NoCommand.TARGET_OUT_OF_BOUNDS
    if not joint.minimum <= target <= joint.maximum:
        return NoCommand.TARGET_OUT_OF_BOUNDS
    return JointCommand(
        joint_name=joint.name,
        position=target,
        position_encoding=JointCommand.POSITION_SI,
    )
