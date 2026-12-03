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
)
from ai.inference.proto.motor_policy_pb2 import MotorPolicy
from ai.models.registry import create_adapter
from config.proto.config_pb2 import Config
from tools.decisions.bag import bag_trace, require_same_clock
from tools.decisions.samples import require_position_unit, validate_sample


def _packet(record, kind, clock_id):
    packet = (
        record
        if isinstance(record, PerceptionPacket)
        else json_format.ParseDict(record, PerceptionPacket())
    )
    validate_sample(packet, kind, kind)
    require_same_clock(clock_id, packet.sample_metadata.host_clock_id)
    return packet


def _rgb(image):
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
        return Rgb8(image.width, image.height, decoded.tobytes())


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
    def __init__(self, config, trace):
        (model,) = config.ai.models.single_models
        self.settings = model.decisions_config
        (self.question,) = self.settings.policy.questions
        self.operator_goal = self.question.HasField("operator_target_location")
        if self.operator_goal:
            self.input_name = "frame"
        else:
            (self.input_name,) = self.question.inputs
        if not self.question.HasField("tracking"):
            raise ValueError("Select a tracking policy preset")
        self.adapter = create_adapter(model, config)
        self.config_id = hashlib.sha256(
            config.SerializeToString(deterministic=True)
        ).hexdigest()
        self.trace = trace
        self.clock = ReplayClock()
        self.now = lambda: self.clock.now
        self.target = trace.get("target") if self.operator_goal else None
        self.goal_revision = int(self.target is not None)
        self.goal_since_ns = trace["start_ns"]
        self.session = None
        self.next_event_ns = math.inf
        self.segment_start_ns = trace["start_ns"]
        self.latest = None
        self.joint_record = None
        self.rows = {}
        self.pending = {}
        self.replies = {}
        self.changed = asyncio.Event()
        self.awaiting_feedback = []

    def set_target(self, target):
        if not self.operator_goal:
            raise ValueError("Select the operator-target tracking capability")
        if target is not None and (not isinstance(target, str) or not target.strip()):
            raise ValueError("Expected a named tracking target")
        if target == self.target:
            return
        if self.session is not None:
            self.session.cancel_pending()
            self.goal_since_ns = self.now()
        self.target = target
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
        if self.joint_record is not None:
            previous = self.joint_record
            if reference == previous:
                return
            if (
                reference["sequence"] <= previous["sequence"]
                or reference["receipt_ns"] < previous["receipt_ns"]
            ):
                raise ValueError("Inconsistent feedback sequence or receipt time")
        self.joint_record = reference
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

    def frame(self, session, generation, packet):
        seq = len(self.rows) + 1
        identity = RequestId(self.trace["run"], self.config_id, generation, seq)
        row = {
            "request": asdict(identity),
            "clock_id": self.trace["host_clock_id"],
            "frame": _reference(packet),
            "input_feedback": self.joint_record,
            "submit_ns": self.now(),
            "command_rad": None,
            "next_measured_feedback": None,
        }
        self.rows[seq] = row
        if self.operator_goal:
            row.update(target=self.target, goal_revision=self.goal_revision)
            if not self.target or row["frame"]["receipt_ns"] < self.goal_since_ns:
                row.update(result_ns=self.now(), outcome="inactive")
                return
        if (
            not packet.sample_metadata.measurement_valid
            or packet.sample_metadata.host_receipt_steady_ns < self.segment_start_ns
        ):
            row.update(result_ns=self.now(), outcome="invalid_evidence")
            return
        try:
            pixels = _rgb(packet.image)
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
            samples += (
                EvidenceSample(
                    "target",
                    SampleId("operator", 0, seq),
                    self.target,
                    evidence.received_monotonic_ns,
                ),
            )
        self.pending[seq] = row
        session.submit(
            PolicyRequest(
                self.settings.policy.requirements.version,
                identity,
                self.question.id,
                samples,
                self.latest,
            )
        )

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
            if (
                outcome == NoCommand.MISSING_MEASURED_POSITION
                and self.now() >= self.next_event_ns
            ):
                row.update(outcome="replay_behind", result_feedback=None)
            self.changed.set()

    def completion_feedback(self):
        return self.latest if self.now() < self.next_event_ns else None

    def dispatch(self, result):
        row = self.rows[result.request_id.sequence]
        if self.now() >= self.next_event_ns:
            row.update(outcome="replay_behind", result_feedback=None)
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
            prepare_query = None
            if self.question.operator_target_location.verify_detected_object:
                from tools.decisions.localization import DetectedObjectQuery

                prepare_query = DetectedObjectQuery(
                    repo_root() / "tools/decisions/yolox.onnx"
                )
            session = await stack.enter_async_context(
                self.adapter.session(
                    run=self.trace["run"],
                    config_id=self.config_id,
                    record=self.record,
                    sink=self.dispatch,
                    client=api,
                    latest_feedback=self.completion_feedback,
                    prepare_query=prepare_query,
                    clock=self.now,
                    schedule_at=self.clock.schedule if scripted else None,
                )
            )
            self.session = session
            stack.callback(setattr, self, "session", None)
            sources = {self.input_name: (self.trace["camera_source"], 0)}
            if self.operator_goal:
                sources["target"] = ("operator", 0)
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
                    if (
                        meta.discontinuity
                        and kind in seen
                        and seen[kind] != meta.sequence
                    ):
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
                            and self.target is not None
                            and self.target != self.trace.get("target")
                        ):
                            raise ValueError(
                                "Use the target recorded in the scripted trace"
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


async def run_demo(config, trace, live, target=None):
    replay = TrackingReplay(config, trace)
    if target is not None:
        replay.set_target(target)
    if replay.operator_goal and not replay.target:
        raise ValueError(
            "Supply --target for this recording or set a tracking goal in chat"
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
        default=root / "config/config_preset/example/decisions_tracking_replay.pbtxt",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--trace", type=Path, default=root / "tools/decisions/head_trace.json"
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
    parser.add_argument("--target", help="Operator target for a standalone replay")
    args = parser.parse_args()
    config = load_tracking_config(args.preset)
    if args.bag and not args.live_decisions:
        parser.error("--bag requires --live-decisions to classify the recorded frames")

    async def replay():
        if args.bag:
            async with bag_trace(config, args.bag) as trace:
                return await run_demo(config, trace, True, args.target)
        return await run_demo(
            config, json.loads(args.trace.read_text()), args.live_decisions, args.target
        )

    for result in asyncio.run(replay()):
        print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
