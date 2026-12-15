import asyncio
import math
import time
from contextlib import AsyncExitStack

import httpx2
from google.protobuf import json_format
from openai import AsyncOpenAI
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.motor_policy import NoCommand
from tools.decisions.pan_tracking import PanTracking
from tools.decisions.sample_validation import require_same_clock, validate_sample


def _packet(record, kind, clock_id):
    packet = (
        record
        if isinstance(record, PerceptionPacket)
        else json_format.ParseDict(record, PerceptionPacket())
    )
    validate_sample(packet, kind, kind)
    require_same_clock(clock_id, packet.sample_metadata.host_clock_id)
    return packet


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


async def _events(source):
    if hasattr(source, "__aiter__"):
        async for event in source:
            yield event
    else:
        for event in source:
            yield event


class TrackingReplay(PanTracking):
    def __init__(self, config, trace):
        super().__init__(config, trace)
        self.clock = ReplayClock()
        self.now = lambda: self.clock.now
        self.next_event_ns = math.inf
        self.replies = {}

    def record(self, event):
        super().record(event)
        if event.phase == "result":
            row = self.rows[event.request_id.sequence]
            if row["outcome"] == "not_published" or (
                event.evaluation.result.outcome == NoCommand.MISSING_MEASURED_POSITION
                and self.now() >= self.next_event_ns
            ):
                row.update(outcome="replay_behind", result_feedback=None)

    def completion_feedback(self):
        return self.latest if self.now() < self.next_event_ns else None

    def dispatch(self, result):
        if self.now() < self.next_event_ns:
            super().dispatch(result)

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
