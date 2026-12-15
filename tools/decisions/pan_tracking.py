import asyncio
import hashlib
import json
import math
import subprocess
import time
from contextlib import asynccontextmanager
from dataclasses import asdict

from google.protobuf import text_format
from PIL import Image

from ai.inference.manifest import repo_root
from ai.inference.motor_policy import (
    EvidenceSample,
    MeasuredPosition,
    MeasuredTarget,
    NoCommand,
    PolicyRequest,
    RequestId,
    Rgb8,
    SampleId,
    goal_capabilities,
)
from ai.inference.proto.motor_policy_pb2 import MotorPolicy
from ai.inference.runtime import ChoicePolicyAdapter, PolicyRuntime
from ai.models.registry import create_adapter
from config.proto.config_pb2 import Config
from tools.decisions.pan_command import configured_pan_range
from tools.decisions.sample_validation import require_position_unit


def color_profiles(image, max_width, *, min_chroma=0):
    hues = (
        "red",
        "orange",
        "yellow",
        "yellow-green",
        "green",
        "spring green",
        "cyan",
        "azure",
        "blue",
        "violet",
        "magenta",
        "rose",
    )
    width, height = min(image.width, max_width), min(image.height, 80)
    thumbnail = image.resize((width, height)).convert("HSV")
    profiles = {}
    for index, (hue, saturation, value) in enumerate(thumbnail.getdata()):
        color = (
            hues[((hue * 12 + 128) // 256) % 12]
            if saturation >= 56
            and value >= 12
            and saturation * value >= min_chroma * 255
            else "neutral"
        )
        if color not in profiles:
            profiles[color] = [0] * width
        profiles[color][index % width] += 1
    for color, columns in sorted(profiles.items()):
        area = sum(columns) / (width * height)
        if area >= 0.001:
            yield color, columns, area


def _body_centers(columns):
    peak = max(columns)
    start = None
    for x, count in enumerate(columns + [0]):
        if 2 * count >= peak:
            if start is None:
                start = x
        elif start is not None:
            yield (start + x) / (2 * len(columns))
            start = None


def _rgb(image, *, describe=None):
    if image.encoding not in ("bgr8", "rgb8") or image.channels != 3:
        raise ValueError("Replay requires a three-channel rgb8 or bgr8 frame")
    if (
        min(image.width, image.height) < 1
        or len(image.data) != image.width * image.height * 3
    ):
        raise ValueError("Invalid frame dimensions")
    with Image.frombytes(
        "RGB",
        (image.width, image.height),
        image.data,
        "raw",
        "BGR" if image.encoding == "bgr8" else "RGB",
    ) as decoded:
        return Rgb8(
            image.width,
            image.height,
            decoded.tobytes(),
            describe(decoded) if describe else "",
        )


def _sample_id(packet):
    meta = packet.sample_metadata
    return SampleId(meta.source_instance_id, 0, meta.sequence)


def _reference(packet):
    return {
        "source": packet.sample_metadata.source_instance_id,
        "sequence": packet.sample_metadata.sequence,
        "receipt_ns": packet.sample_metadata.host_receipt_steady_ns,
        "packet_robot_time_s": packet.timestamp,
    }


class PanTracking:
    sample_period_ns = 500_000_000

    def __init__(self, config, trace):
        (model,) = config.ai.models.single_models
        self.adapter = create_adapter(model, config)
        if not isinstance(self.adapter, ChoicePolicyAdapter):
            raise ValueError("Tracking requires a named choice policy")
        self.runtime = PolicyRuntime(self.adapter)
        self.settings = self.adapter.settings
        (self.question,) = self.settings.policy.questions
        self.operator_goal = self.question.HasField("operator_goal")
        if self.operator_goal:
            self.input_name = "frame"
        else:
            (self.input_name,) = self.question.inputs
        if not self.question.HasField("tracking"):
            raise ValueError("Select a tracking policy preset")
        tracking = self.question.tracking
        self.focal_widths = None
        if tracking.HasField("horizontal_focal_length_widths"):
            self.focal_widths = tracking.horizontal_focal_length_widths
            if not math.isfinite(self.focal_widths) or self.focal_widths <= 0:
                raise ValueError("Tracking focal length must be finite and positive")
        self.config_id = hashlib.sha256(
            config.SerializeToString(deterministic=True)
        ).hexdigest()
        self.trace = trace
        self.now = time.monotonic_ns
        self.goal = trace.get("goal") if self.operator_goal else None
        self.goal_context = ()
        self.goal_origin_rad = None
        self.action_range_rad = (
            configured_pan_range(config, self.question) if self.operator_goal else None
        )
        self.last_goal_outcome = None
        self.single_step = False
        self._previous_delta = 0.0
        self.goal_revision = int(self.goal is not None)
        self.goal_since_ns = trace["start_ns"]
        self.session = None
        self.segment_start_ns = trace["start_ns"]
        self._last_sequences = {}
        self.segment = 0
        self.latest = None
        self.joint_record = None
        self.observation_waiter = None
        self.previous_position = None
        self.rows = {}
        self.pending = {}
        self.changed = asyncio.Event()
        self.awaiting_feedback = []

    @asynccontextmanager
    async def open_policy(self, client, *, schedule_at=None):
        sources = {self.input_name: (self.trace["camera_source"], 0)}
        if self.operator_goal:
            sources["goal"] = ("operator", 0)
        async with self.runtime.session(
            run=self.trace["run"],
            config_id=self.config_id,
            record=self.record,
            sink=self.dispatch,
            client=client,
            latest_feedback=self.completion_feedback,
            clock=self.now,
            schedule_at=schedule_at,
        ) as session:
            self.generation = session.start(
                trigger=self.input_name,
                sources=sources,
                feedback=(self.trace["joint_source"], 0),
            )
            self.session = session
            try:
                yield session
            finally:
                self.session = None

    @staticmethod
    def pan_step(delta, previous):
        reversing = delta * previous < 0
        return (delta * 0.5 if reversing else delta), reversing

    def _centering_hints(self, image, measured, targets):
        capabilities = goal_capabilities(
            self.settings.policy,
            self.question,
            self.action_range_rad,
            measured_rad=measured.value if measured else None,
        )
        actions = capabilities["actions"]
        steps = {
            label: action.get("step_rad", 0.0)
            for label, action in actions.items()
            if "step_rad" in action or action.get("goal_effect") == "KEEP_GOAL"
        }
        if not steps:
            return ""
        hints = {}
        adaptive = self.question.operator_goal.allow_measured_targets
        lower, upper = capabilities["range_rad"]
        increments = [
            abs(c.position_delta)
            for c in self.question.choices
            if c.HasField("position_delta")
        ]
        largest_step = max(increments, default=0)
        deadband = min(increments, default=0) / 2
        labels = {c.label for c in self.question.choices}
        for color, columns, area in color_profiles(
            image, 240, min_chroma=40 if adaptive else 0
        ):
            if color == "neutral" or area > 0.5:
                continue
            peak = max(columns)
            centers = list(_body_centers(columns))
            if len(centers) != 1:
                continue
            angle = math.atan((centers[0] - 0.5) / self.focal_widths)
            hints[color] = min(steps, key=lambda label: abs(steps[label] - angle))
            if (
                adaptive
                and measured is not None
                and not self.single_step
                and peak >= 3
                and sum(2 * count >= peak for count in columns) >= 3
                and abs(angle) > largest_step
                and lower <= measured.value <= upper
                and len(self.question.choices) + len(targets) < 255
            ):
                target = min(upper, max(lower, measured.value + angle))
                label = f"center_{color.replace('-', '_')}"
                travel = abs(target - measured.value)
                if label not in labels and (
                    travel > largest_step
                    or (steps[hints[color]] == 0 and travel > deadband)
                ):
                    targets.append(
                        MeasuredTarget(
                            label,
                            target,
                            f"Center the {color} region at {centers[0]:.0%} "
                            "from the left, within joint travel.",
                        )
                    )
                    hints[color] = label
        return "Measured centering actions for this frame, by color: " + json.dumps(
            hints
        )

    def describe_frame(self, image, measured=None, *, targets=None):
        if self.focal_widths is not None:
            return self._centering_hints(
                image, measured or self.latest, targets if targets is not None else []
            )
        measurements = []
        for color, columns, area in color_profiles(image, 120):
            total = sum((x + 0.5) * count for x, count in enumerate(columns))
            x = round(total / sum(columns) / len(columns), 2)
            region = "left" if x < 0.45 else "right" if x > 0.55 else "center"
            measurements.append(
                f"{color} pixels average {round(100 * x)}% from the left edge "
                f"({region}, {area:.1%} of the frame)"
            )
        return (
            "Current camera measurements (pixel colors, not object detections): "
            + "; ".join(measurements)
        )

    def set_goal(self, goal, *, single_step=False, context=()):
        if not self.operator_goal:
            raise ValueError("Select the operator goal policy")
        if goal is not None and (not isinstance(goal, str) or not goal.strip()):
            raise ValueError("Expected an operator goal")
        if (
            goal == self.goal
            and single_step == self.single_step
            and context == self.goal_context
        ):
            return
        if self.session is not None:
            self.session.cancel_pending()
            self.goal_since_ns = self.now()
        self.last_goal_outcome = None
        self.goal = goal
        self.single_step = single_step
        self.goal_context = context
        self.goal_origin_rad = None
        self.goal_revision += 1
        self._previous_delta = 0.0

    def check_segment(self, kind, meta):
        previous = self._last_sequences.get(kind)
        self._last_sequences[kind] = meta.sequence
        if meta.discontinuity and previous != meta.sequence:
            self.segment += 1
            self._previous_delta = 0.0
            self.segment_start_ns = max(
                self.segment_start_ns, meta.host_receipt_steady_ns
            )
            if self.session is not None:
                self.session.cancel_pending()
            self.latest = self.joint_record = None
            self.awaiting_feedback.clear()

    def position(self, packet):
        meta = packet.sample_metadata
        angle = packet.position.position
        if meta.native_unit != "rad":
            calibration = self.question.tracking.calibration
            require_position_unit(
                meta.native_unit, calibration.native_unit, meta.source_instance_id
            )
            angle = (angle - calibration.zero) * calibration.radians_per_unit
        measured = MeasuredPosition(
            self.question.joint_name,
            _sample_id(packet),
            angle,
            MotorPolicy.Joint.RADIANS,
            meta.host_receipt_steady_ns,
        )
        reference = {
            **_reference(packet),
            "position_rad": measured.value if math.isfinite(measured.value) else None,
            "valid": meta.measurement_valid and math.isfinite(measured.value),
        }
        if self.previous_position is not None:
            previous = self.previous_position
            if reference == previous:
                return
            if (
                reference["sequence"] <= previous["sequence"]
                or reference["receipt_ns"] < previous["receipt_ns"]
            ):
                raise ValueError("Inconsistent feedback sequence or receipt time")
        self.previous_position = self.joint_record = reference
        self.latest = (
            measured
            if meta.measurement_valid and math.isfinite(measured.value)
            else None
        )
        if self.latest is not None:
            for row in self.awaiting_feedback:
                if reference["receipt_ns"] > row["result_ns"]:
                    row["next_measured_feedback"] = reference
            self.awaiting_feedback = [
                row
                for row in self.awaiting_feedback
                if row["next_measured_feedback"] is None
            ]

    def next_observation(self):
        if self.observation_waiter is not None and not self.observation_waiter.done():
            raise ValueError("An observation is already pending")
        self.observation_waiter = asyncio.get_running_loop().create_future()
        return self.observation_waiter

    def offer_observation(self, packet):
        waiter = self.observation_waiter
        if waiter is None or waiter.done() or self.latest is None:
            return
        meta = packet.sample_metadata
        stamp = meta.host_receipt_steady_ns
        measured = self.latest.received_monotonic_ns
        now = self.now()
        age = self.settings.max_receipt_age_ms * 1_000_000
        if (
            not meta.measurement_valid
            or meta.host_clock_id != self.trace["host_clock_id"]
            or self.latest.id.source != self.trace["joint_source"]
            or meta.source_instance_id != self.trace["camera_source"]
            or min(stamp, measured) < self.segment_start_ns
            or not 0 <= now - stamp < age
            or not 0 <= now - measured < age
            or abs(stamp - measured)
            > self.question.tracking.max_sample_skew_ms * 1_000_000
        ):
            return
        try:
            frame = _rgb(packet.image)
        except ValueError:
            return
        waiter.set_result(
            (
                frame,
                {
                    "frame": _reference(packet),
                    "joint": self.latest.joint_name,
                    "encoder": self.joint_record,
                },
            )
        )

    def frame(self, session, generation, packet, *, feedback=None):
        measured, reference = feedback or (self.latest, self.joint_record)
        self.offer_observation(packet)
        seq = len(self.rows) + 1
        identity = RequestId(self.trace["run"], self.config_id, generation, seq)
        row = {
            "request": asdict(identity),
            "clock_id": self.trace["host_clock_id"],
            "frame": _reference(packet),
            "input_feedback": reference,
            "submit_ns": self.now(),
            "command_rad": None,
            "next_measured_feedback": None,
        }
        self.rows[seq] = row
        if self.operator_goal:
            row.update(goal=self.goal, goal_revision=self.goal_revision)
            if not self.goal or row["frame"]["receipt_ns"] < self.goal_since_ns:
                row.update(result_ns=self.now(), outcome="inactive")
                return
        if (
            not packet.sample_metadata.measurement_valid
            or packet.sample_metadata.host_receipt_steady_ns < self.segment_start_ns
        ):
            row.update(result_ns=self.now(), outcome="invalid_evidence")
            return
        targets = []
        try:
            pixels = _rgb(
                packet.image,
                describe=(
                    (
                        lambda image: self.describe_frame(
                            image, measured, targets=targets
                        )
                    )
                    if self.operator_goal
                    else None
                ),
            )
        except ValueError:
            row.update(result_ns=self.now(), outcome="invalid_evidence")
            return
        evidence = EvidenceSample(
            self.input_name,
            _sample_id(packet),
            pixels,
            packet.sample_metadata.host_receipt_steady_ns,
        )
        samples = (evidence,)
        if self.operator_goal:
            if self.goal_origin_rad is None and measured is not None:
                self.goal_origin_rad = measured.value
            samples += (
                EvidenceSample(
                    "goal",
                    SampleId("operator", 0, seq),
                    json.dumps(
                        {
                            "instruction": self.goal,
                            "context": self.goal_context,
                            "initial_position_rad": self.goal_origin_rad,
                        }
                    ),
                    evidence.received_monotonic_ns,
                ),
            )
        if pixels.description:
            row["frame_description"] = pixels.description
        if targets:
            row["measured_targets"] = {
                target.label: target.position for target in targets
            }
        self.pending[seq] = row
        request = PolicyRequest(
            self.settings.policy.requirements.version,
            identity,
            self.question.id,
            samples,
            measured,
            self.action_range_rad,
            tuple(targets),
        )
        session.submit(request)
        return request

    def record(self, event):
        if event.phase == "result":
            seq = event.request_id.sequence
            self.pending.pop(seq, None)
            row = self.rows[seq]
            outcome = event.evaluation.result.outcome
            row.update(
                result_ns=event.monotonic_ns,
                decision=event.evaluation.details,
                result_feedback=self.joint_record,
                outcome=outcome.value if isinstance(outcome, NoCommand) else "command",
            )
            if not isinstance(outcome, NoCommand) and row["command_rad"] is None:
                row["outcome"] = "not_published"
            if (
                self.operator_goal
                and self.goal
                and row.get("goal_revision") == self.goal_revision
            ):
                if row["outcome"] == "command":
                    self._previous_delta = row.get("pan_delta_rad", 0.0)
                elif outcome == NoCommand.NO_COMMAND:
                    self._previous_delta = 0.0
                ended = outcome in (
                    NoCommand.GOAL_COMPLETE,
                    NoCommand.CLARIFICATION_REQUIRED,
                )
                stepped = self.single_step and (
                    row["outcome"] == "command" or outcome == NoCommand.NO_COMMAND
                )
                if ended or stepped:
                    self.set_goal(None)
                    self.last_goal_outcome = (
                        row["outcome"] if ended else "single_step_finished"
                    )
            self.changed.set()

    def completion_feedback(self):
        return self.latest

    def dispatch(self, result):
        row = self.rows[result.request_id.sequence]
        row["command_rad"] = result.outcome.position
        self.awaiting_feedback.append(row)


def load_tracking_config(path):
    root = repo_root()
    subprocess.run(
        [root / "config/joshua_validate_config", "--config", path],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return text_format.Parse(path.read_text(), Config())
