import argparse
import asyncio
import hashlib
import json
import math
import subprocess
import time
from contextlib import AsyncExitStack
from dataclasses import asdict
from pathlib import Path

import httpx2
from google.protobuf import json_format, text_format
from openai import AsyncOpenAI
from PIL import Image
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.manifest import repo_root
from ai.inference.motor_policy import (
    EvidenceSample,
    MeasuredPosition,
    NoCommand,
    PolicyRequest,
    RequestId,
    Rgb8,
    SampleId,
    goal_capabilities,
)
from ai.inference.proto.motor_policy_pb2 import MotorPolicy
from ai.models.registry import create_adapter
from config.proto.config_pb2 import Config
from tools.decisions.bag import bag_trace, require_same_clock
from tools.decisions.pan_command import configured_pan_range
from tools.decisions.sample_validation import require_position_unit, validate_sample


def _packet(record, kind, clock_id):
    packet = (
        record
        if isinstance(record, PerceptionPacket)
        else json_format.ParseDict(record, PerceptionPacket())
    )
    validate_sample(packet, kind, kind)
    require_same_clock(clock_id, packet.sample_metadata.host_clock_id)
    return packet


def color_profiles(image, max_width):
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
            if saturation >= 56 and value >= 12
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


def _scripted_response(model, trial):
    status = trial.get("http_status", 200)
    if status != 200:
        return httpx2.Response(status, json={"error": {"message": "scripted failure"}})
    return httpx2.Response(200, json={"model": model, "answers": [trial["answer"]]})


class ReplayClock:
    def __init__(self):
        self.now = 0
        self.deadlines = {}

    def schedule(self, deadline, callback, item):
        handle = asyncio.get_running_loop().create_future()
        self.deadlines[handle] = (deadline, callback, item)
        return handle

    def advance(self, now):
        if type(now) is not int or now < self.now:
            raise ValueError("Replay events must be in steady-clock order")
        for handle, (deadline, callback, item) in sorted(
            self.deadlines.items(), key=lambda entry: entry[1][0]
        ):
            if handle.cancelled():
                del self.deadlines[handle]
            elif deadline <= now:
                del self.deadlines[handle]
                self.now = deadline
                callback(item)
        self.now = now


def _reference(packet):
    return {
        "source": packet.sample_metadata.source_instance_id,
        "sequence": packet.sample_metadata.sequence,
        "receipt_ns": packet.sample_metadata.host_receipt_steady_ns,
        "packet_robot_time_s": packet.timestamp,
    }


async def _events(source):
    if hasattr(source, "__aiter__"):
        async for event in source:
            yield event
    else:
        for event in source:
            yield event


class TrackingReplay:
    sample_period_ns = 500_000_000

    def __init__(self, config, trace):
        (model,) = config.ai.models.single_models
        self.settings = model.decisions_config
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
        self.adapter = create_adapter(model, config)
        self.config_id = hashlib.sha256(
            config.SerializeToString(deterministic=True)
        ).hexdigest()
        self.trace = trace
        self.clock = ReplayClock()
        self.now = lambda: self.clock.now
        self.goal = trace.get("goal") if self.operator_goal else None
        self.goal_context = ()
        self.goal_origin_rad = None
        self.action_range_rad = (
            configured_pan_range(config, self.question) if self.operator_goal else None
        )
        self.last_goal_outcome = None
        self.single_step = False
        self.goal_revision = int(self.goal is not None)
        self.goal_since_ns = trace["start_ns"]
        self.session = None
        self.next_event_ns = math.inf
        self.segment_start_ns = trace["start_ns"]
        self.latest = None
        self.joint_record = None
        self.observation_waiter = None
        self.previous_position = None
        self.rows = {}
        self.pending = {}
        self.replies = {}
        self.changed = asyncio.Event()
        self.awaiting_feedback = []

    @staticmethod
    def pan_step(delta, previous):
        reversing = delta * previous < 0
        return (delta * 0.5 if reversing else delta), reversing

    def _centering_hints(self, image, measured):
        actions = goal_capabilities(
            self.settings.policy,
            self.question,
            self.action_range_rad,
            measured_rad=measured.value if measured else None,
        )["actions"]
        steps = {
            label: action.get("step_rad", 0.0)
            for label, action in actions.items()
            if "step_rad" in action or action.get("goal_effect") == "KEEP_GOAL"
        }
        if not steps:
            return ""
        hints = {}
        for color, columns, area in color_profiles(image, 240):
            if color == "neutral" or area > 0.5:
                continue
            centers = list(_body_centers(columns))
            if len(centers) != 1:
                continue
            angle = math.atan((centers[0] - 0.5) / self.focal_widths)
            hints[color] = min(steps, key=lambda label: abs(steps[label] - angle))
        return "Measured centering actions for this frame, by color: " + json.dumps(
            hints
        )

    def describe_frame(self, image, measured=None):
        if self.focal_widths is not None:
            return self._centering_hints(image, measured or self.latest)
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
        try:
            pixels = _rgb(
                packet.image,
                describe=(
                    (lambda image: self.describe_frame(image, measured))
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
        self.pending[seq] = row
        request = PolicyRequest(
            self.settings.policy.requirements.version,
            identity,
            self.question.id,
            samples,
            measured,
            self.action_range_rad,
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
            if (not isinstance(outcome, NoCommand) and row["command_rad"] is None) or (
                outcome == NoCommand.MISSING_MEASURED_POSITION
                and self.now() >= self.next_event_ns
            ):
                row.update(outcome="replay_behind", result_feedback=None)
            if (
                self.operator_goal
                and self.goal
                and row.get("goal_revision") == self.goal_revision
            ):
                ended = outcome in (
                    NoCommand.GOAL_COMPLETE,
                    NoCommand.CLARIFICATION_REQUIRED,
                )
                stepped = self.single_step and (
                    not isinstance(outcome, NoCommand)
                    or outcome == NoCommand.NO_COMMAND
                )
                if ended or stepped:
                    self.set_goal(None)
                    self.last_goal_outcome = (
                        row["outcome"] if ended else "single_step_finished"
                    )
            self.changed.set()

    def completion_feedback(self):
        return self.latest if self.now() < self.next_event_ns else None

    def dispatch(self, result):
        row = self.rows[result.request_id.sequence]
        if self.now() >= self.next_event_ns:
            return
        row["command_rad"] = result.outcome.position
        self.awaiting_feedback.append(row)

    async def respond(self, request):
        if request.url.path != "/v1/decisions":
            raise ValueError("Unexpected endpoint")
        seq = next(iter(self.pending))
        waiter = asyncio.get_running_loop().create_future()
        self.replies[seq] = waiter
        self.changed.set()
        try:
            reply = await waiter
            return _scripted_response(self.settings.model, reply)
        finally:
            self.replies.pop(seq, None)
            self.changed.set()

    async def settle(self):
        while self.pending:
            first = next(iter(self.pending))
            waiter = self.replies.get(first)
            if waiter is not None and not waiter.done():
                return
            self.changed.clear()
            await self.changed.wait()

    async def run(self, live_client=None):
        scripted = live_client is None
        start_ns = self.trace["start_ns"]
        self.clock.advance(start_ns)
        playback_origin = None

        def playback_now():
            if playback_origin is None:
                return start_ns
            return start_ns + (time.monotonic_ns() - playback_origin)

        async with AsyncExitStack() as stack:
            api = live_client
            if scripted:
                api = await stack.enter_async_context(
                    AsyncOpenAI(
                        api_key="offline-replay",
                        http_client=httpx2.AsyncClient(
                            transport=httpx2.MockTransport(self.respond)
                        ),
                    )
                )
            else:
                self.now = playback_now
            session = await stack.enter_async_context(
                self.adapter.session(
                    run=self.trace["run"],
                    config_id=self.config_id,
                    record=self.record,
                    sink=self.dispatch,
                    client=api,
                    latest_feedback=self.completion_feedback,
                    clock=self.now,
                    schedule_at=self.clock.schedule if scripted else None,
                )
            )
            self.session = session
            stack.callback(setattr, self, "session", None)
            sources = {self.input_name: (self.trace["camera_source"], 0)}
            if self.operator_goal:
                sources["goal"] = ("operator", 0)
            generation = session.start(
                trigger=self.input_name,
                sources=sources,
                feedback=(self.trace["joint_source"], 0),
            )
            playback_origin = time.monotonic_ns()
            seen = {}
            previous = start_ns
            async for event in _events(self.trace["events"]):
                kind = event["kind"]
                at = event["at_ns"]
                if type(at) is not int or at < previous:
                    raise ValueError("Replay events must be in steady-clock order")
                previous = at
                if scripted:
                    self.clock.advance(at)
                elif kind == "reply":
                    continue
                else:
                    self.next_event_ns = at
                    await asyncio.sleep(max(0, at - self.now()) / 1e9)
                if kind in ("position", "frame"):
                    packet = _packet(
                        event["packet"],
                        "image" if kind == "frame" else kind,
                        self.trace["host_clock_id"],
                    )
                    if packet.sample_metadata.host_receipt_steady_ns > at:
                        raise ValueError("Sample receipt is later than its delivery")
                    meta = packet.sample_metadata
                    source = self.trace[
                        "camera_source" if kind == "frame" else "joint_source"
                    ]
                    if meta.source_instance_id != source:
                        raise ValueError(f"Unexpected {kind} source")
                    if meta.discontinuity and seen.get(kind) != meta.sequence:
                        session.cancel_pending()
                        self.segment_start_ns = max(
                            self.segment_start_ns, meta.host_receipt_steady_ns
                        )
                        self.latest = self.joint_record = None
                        self.awaiting_feedback.clear()
                    seen[kind] = meta.sequence
                    if kind == "position":
                        if meta.host_receipt_steady_ns >= self.segment_start_ns:
                            self.position(packet)
                    else:
                        if (
                            scripted
                            and self.operator_goal
                            and self.goal is not None
                            and self.goal != self.trace.get("goal")
                        ):
                            raise ValueError(
                                "Use the goal recorded in the scripted trace"
                            )
                        self.frame(session, generation, packet)
                elif kind == "reply":
                    seq = event["request_sequence"]
                    if seq not in self.rows:
                        raise ValueError("Reply references an unknown frame request")
                    if seq in self.pending:
                        waiter = self.replies.get(seq)
                        if waiter is None or waiter.done():
                            raise ValueError("Reply has no matching in-flight request")
                        waiter.set_result(event)
                    elif self.rows[seq]["outcome"] not in (
                        "expired",
                        "inactive",
                        "invalid_evidence",
                    ):
                        raise ValueError("Unexpected repeated or unmatched reply")
                elif kind == "stop":
                    session.stop()
                else:
                    raise ValueError(f"Unknown replay event: {kind}")
                if scripted:
                    await self.settle()
            self.next_event_ns = math.inf
            while self.pending and not scripted:
                self.changed.clear()
                await self.changed.wait()
            if self.pending:
                raise ValueError("Trace ended with outstanding requests")
        for row in self.rows.values():
            row["provider"] = "scripted" if scripted else "live"
        return list(self.rows.values())


def load_tracking_config(path):
    root = repo_root()
    subprocess.run(
        [root / "config/joshua_validate_config", "--config", path],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return text_format.Parse(path.read_text(), Config())


async def run_demo(config, trace, live, goal=None):
    replay = TrackingReplay(config, trace)
    if goal is not None:
        replay.set_goal(goal)
    if replay.operator_goal and not replay.goal:
        raise ValueError(
            "Supply --goal for this recording or set a tracking goal in chat"
        )
    if live:
        async with AsyncOpenAI() as api:
            return await replay.run(api)
    return await replay.run()


def main():
    root = repo_root()
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--preset",
        type=Path,
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--trace", type=Path, default=root / "tools/decisions/tracking_trace.json"
    )
    source.add_argument(
        "--bag",
        type=Path,
        help="Read the two preset observation topics from a ROS 2 bag",
    )
    parser.add_argument(
        "--live-decisions",
        action="store_true",
        help="Send recorded frames to the Decisions API during timed playback",
    )
    parser.add_argument("--goal", help="Operator goal for a standalone replay")
    args = parser.parse_args()
    default_mode = "hardware" if args.bag else "simulation"
    preset = (
        args.preset
        or root
        / f"config/config_preset/example/decisions_tracking_{default_mode}.pbtxt"
    )
    config = load_tracking_config(preset)
    if args.bag and not args.live_decisions:
        parser.error("--bag requires --live-decisions to classify the recorded frames")

    async def replay():
        if args.bag:
            async with bag_trace(config, args.bag) as trace:
                return await run_demo(config, trace, True, args.goal)
        return await run_demo(
            config, json.loads(args.trace.read_text()), args.live_decisions, args.goal
        )

    for result in asyncio.run(replay()):
        print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
