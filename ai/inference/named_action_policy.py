from __future__ import annotations

import json
import math
from dataclasses import dataclass
from enum import Enum

from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.proto.named_action_policy_pb2 import NamedActionPolicy


@dataclass(frozen=True)
class TrackingThresholds:
    min_confidence: float
    max_displacement_rad: float

    def __post_init__(self):
        if type(self.min_confidence) is not float or not 0 <= self.min_confidence <= 1:
            raise ValueError("min_confidence must be a double in [0, 1]")
        if (
            type(self.max_displacement_rad) is not float
            or not math.isfinite(self.max_displacement_rad)
            or self.max_displacement_rad < 0
        ):
            raise ValueError("max_displacement_rad must be a finite nonnegative double")

    @classmethod
    def from_settings(cls, settings):
        (question,) = settings.policy.questions
        if not question.tracking.HasField("max_displacement_rad"):
            raise ValueError("Live tuning requires a configured displacement limit")
        return cls(settings.min_confidence, question.tracking.max_displacement_rad)

    def apply_to(self, settings):
        (question,) = settings.policy.questions
        settings.min_confidence = self.min_confidence
        question.tracking.max_displacement_rad = self.max_displacement_rad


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
    tracking_focal_widths: float | None = None

    @property
    def directional(self) -> bool:
        return self.tracking_focal_widths is not None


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
    if kind == NamedActionPolicy.Evidence.RGB8:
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
    if kind == NamedActionPolicy.Evidence.TEXT:
        return True
    if kind != NamedActionPolicy.Evidence.JSON:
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
                "goal_effect": NamedActionPolicy.NoCommand.GoalEffect.Name(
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
        if question.operator_goal.directional_tracking:
            return (
                "Locate the subject specified by the operator in this image. "
                "Choose the horizontal zone containing the center of its main body, "
                "excluding handles. Measure x from 0% at the left edge to 100% at "
                "the right edge. Hold if centered, missing, clipped or ambiguous. "
                "Keep tracking active when the subject disappears."
            )
        return (
            "For centering, align the requested subject's main body centerline "
            "with the frame center. Hold when missing or ambiguous. For other "
            "goals, select the action that best fulfills the instruction."
        )
    return question.prompt


def _valid_target(target, request, joint):
    return (
        isinstance(target, MeasuredTarget)
        and isinstance(target.label, str)
        and bool(target.label.strip())
        and type(target.position) in (int, float)
        and joint.minimum <= target.position <= joint.maximum
        and (
            request.action_range_rad is None
            or request.action_range_rad[0]
            <= target.position
            <= request.action_range_rad[1]
        )
    )


def _direction_question(question, request, joint):
    focal = request.tracking_focal_widths
    if (
        not question.operator_goal.directional_tracking
        or not question.HasField("tracking")
        or request.measured_targets
        or type(focal) not in (int, float)
        or not math.isfinite(focal)
        or focal <= 0
        or (
            question.tracking.HasField("horizontal_focal_length_widths")
            and focal != question.tracking.horizontal_focal_length_widths
        )
    ):
        return NoCommand.INVALID_EVIDENCE
    lower, upper = joint.minimum, joint.maximum
    if request.action_range_rad is not None:
        lower = max(lower, request.action_range_rad[0])
        upper = min(upper, request.action_range_rad[1])
    origin = request.measured.value
    if not lower <= origin <= upper:
        return NoCommand.INVALID_MEASURED_POSITION
    bound = NamedActionPolicy.Question()
    bound.CopyFrom(question)
    bound.ClearField("choices")
    for label, start, end, center in (
        ("far_left", 0, 32, 25),
        ("pan_left", 32, 43, 39),
        ("near_left", 43, 48, 46),
        ("near_right", 52, 57, 54),
        ("pan_right", 57, 68, 61),
        ("far_right", 68, 100, 75),
    ):
        choice = bound.choices.add(
            label=label,
            description=f"Subject center at x between {start}% and {end}%.",
        )
        offset = math.atan((center - 50) / (100 * focal))
        target = min(upper, max(lower, origin + offset))
        if target == origin:
            choice.no_command.SetInParent()
        else:
            choice.position = target
    bound.choices.add(
        label="hold",
        description="Center at x from 48% to 52%, missing, clipped or ambiguous.",
    ).no_command.SetInParent()
    bound.choices.add(
        label="stop",
        description=(
            "End the goal if the operator requests a stop or a one-time task "
            "is complete."
        ),
    ).no_command.goal_effect = NamedActionPolicy.NoCommand.COMPLETE_GOAL
    return bound


def bind_question(
    policy: NamedActionPolicy, request: PolicyRequest
) -> NamedActionPolicy.Question | NoCommand:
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
    if request.directional:
        return _direction_question(question, request, joint)
    if question.operator_goal.directional_tracking:
        fixed = NamedActionPolicy.Question()
        fixed.CopyFrom(question)
        fixed.operator_goal.directional_tracking = False
        question = fixed
    if request.measured_targets:
        if (
            not question.operator_goal.allow_measured_targets
            or not question.HasField("tracking")
            or len(request.measured_targets) + len(question.choices) > 255
        ):
            return NoCommand.INVALID_EVIDENCE
        labels = {choice.label for choice in question.choices}
        bound = NamedActionPolicy.Question()
        bound.CopyFrom(question)
        for target in request.measured_targets:
            if (
                not _valid_target(target, request, joint)
                or target.label in labels
                or not isinstance(target.description, str)
                or not target.description.strip()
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
    policy: NamedActionPolicy,
    request: PolicyRequest,
    question: NamedActionPolicy.Question,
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
        if (
            request.directional
            and choice.HasField("position")
            and (choice.position - latest.value) * (choice.position - measured.value)
            <= 0
        ):
            return NoCommand.NO_COMMAND
        measured = latest
    if choice.HasField("no_command"):
        if choice.no_command.goal_effect == NamedActionPolicy.NoCommand.COMPLETE_GOAL:
            return NoCommand.GOAL_COMPLETE
        if choice.no_command.goal_effect == NamedActionPolicy.NoCommand.ASK_OPERATOR:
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
