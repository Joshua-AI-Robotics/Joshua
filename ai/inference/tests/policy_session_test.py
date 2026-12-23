import asyncio
import unittest
from dataclasses import replace

from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.named_action_policy import (
    EvidenceSample,
    MeasuredPosition,
    NoCommand,
    PolicyRequest,
    PolicyResult,
    RequestId,
    SampleId,
    sample_ids,
)
from ai.inference.policy_session import Evaluation, PolicySession


class PolicySessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 2_000_000
        self.entered = asyncio.Queue()
        self.admitted = asyncio.Queue()
        self.events = []
        self.sink = []
        self.session = PolicySession(
            run="r",
            config="c",
            deadline_ms=1000,
            max_receipt_age_ms=100,
            evaluate=self.evaluate,
            record=self.record,
            sink=self.sink.append,
            clock=lambda: self.now,
        )
        self.addAsyncCleanup(self.session.close)
        self.gen = self.start(0)

    def record(self, event):
        self.events.append(event)
        if event.phase == "result":
            self.admitted.put_nowait(event.evaluation.result.outcome)

    def start(self, source_generation):
        return self.session.start(
            trigger="view", sources={"view": ("cam", source_generation)}
        )

    async def evaluate(self, request):
        gate = asyncio.get_running_loop().create_future()
        self.entered.put_nowait((request.id.sequence, gate))
        try:
            result_id = await asyncio.shield(gate)
        except asyncio.CancelledError:
            if not getattr(self, "complete_after_stop", False):
                raise
            self.cancel_seen.set()
            result_id = await gate
        return Evaluation(
            PolicyResult(
                result_id,
                sample_ids(request),
                JointCommand(
                    joint_name="j",
                    position=0.25,
                    position_encoding=JointCommand.POSITION_SI,
                ),
            ),
            {},
        )

    def req(self, n, source=0):
        return PolicyRequest(
            1,
            RequestId("r", "c", self.gen, n),
            "q",
            (EvidenceSample("view", SampleId("cam", source, n), "left", self.now),),
        )

    async def take(self, queue):
        return await asyncio.wait_for(queue.get(), 1)

    async def test_one_active_one_latest_pending(self):
        first = self.req(1)
        self.session.submit(first)
        _, gate = await self.take(self.entered)
        self.session.submit(self.req(2))
        self.session.submit(self.req(3))
        self.assertEqual(await self.take(self.admitted), NoCommand.SUPERSEDED)
        self.assertTrue(self.entered.empty())
        gate.set_result(first.id)
        self.assertIsInstance(await self.take(self.admitted), JointCommand)
        sequence, gate = await self.take(self.entered)
        self.assertEqual(sequence, 3)
        gate.set_result(self.req(3).id)
        self.assertIsInstance(await self.take(self.admitted), JointCommand)
        self.assertEqual([r.request_id.sequence for r in self.sink], [1, 3])

    async def test_stop_reset_and_sources(self):
        first = self.req(1)
        self.session.submit(first)
        await self.take(self.entered)
        self.session.submit(self.req(2))
        self.session.stop()
        self.assertEqual(await self.take(self.admitted), NoCommand.INACTIVE)
        self.assertEqual(await self.take(self.admitted), NoCommand.INACTIVE)
        self.assertEqual(self.session.submit(self.req(3)), NoCommand.INACTIVE)
        self.gen = self.start(1)
        self.assertEqual(self.session.submit(first), NoCommand.WRONG_SESSION)
        self.assertEqual(self.session.submit(self.req(3)), NoCommand.WRONG_SOURCE)
        for change in ({"config": "old"}, {"run": "old"}):
            req = self.req(3, 1)
            self.assertEqual(
                self.session.submit(replace(req, id=replace(req.id, **change))),
                NoCommand.WRONG_SESSION,
            )
        req = self.req(3, 1)
        self.assertIsNone(self.session.submit(req))
        seq, gate = await self.take(self.entered)
        self.assertEqual(seq, 3)
        gate.set_result(first.id)
        await self.session.close()
        self.assertFalse(self.sink)
        with self.assertRaises(ValueError):
            self.start(0)

    async def test_late_reply_cannot_dispatch_after_source_switch(self):
        self.complete_after_stop = True
        self.cancel_seen = asyncio.Event()
        old = self.req(1)
        self.session.submit(old)
        _, old_gate = await self.take(self.entered)
        self.session.stop()
        self.assertEqual(await self.take(self.admitted), NoCommand.INACTIVE)
        await asyncio.wait_for(self.cancel_seen.wait(), 1)
        self.gen = self.start(1)
        fresh = self.req(1, 1)
        self.session.submit(fresh)
        old_gate.set_result(old.id)
        _, fresh_gate = await self.take(self.entered)
        self.assertFalse(self.sink)
        fresh_gate.set_result(fresh.id)
        self.assertIsInstance(await self.take(self.admitted), JointCommand)
        self.assertEqual([r.request_id for r in self.sink], [fresh.id])

    async def test_age_duplicate_and_late_completion(self):
        stale = self.req(1)
        self.now += 101_000_000
        self.assertEqual(self.session.submit(stale), NoCommand.EXPIRED)
        await self.take(self.admitted)
        first = self.req(1)
        self.session.submit(first)
        _, gate = await self.take(self.entered)
        duplicate = replace(first, id=replace(first.id, sequence=2))
        self.assertEqual(self.session.submit(duplicate), NoCommand.DUPLICATE)
        await self.take(self.admitted)
        self.now += 100_000_000
        gate.set_result(first.id)
        self.assertEqual(await self.take(self.admitted), NoCommand.EXPIRED)
        self.assertFalse(self.sink)

    async def test_cancel_from_synchronous_callbacks(self):
        for sequence, phase in enumerate(("submitted", "evaluated"), 1):
            with self.subTest(phase=phase):

                def cancel(event):
                    self.record(event)
                    if event.phase == phase:
                        self.session.cancel_pending()

                self.session._record = cancel
                request = self.req(sequence)
                outcome = self.session.submit(request)
                if phase == "submitted":
                    self.assertEqual(outcome, NoCommand.INACTIVE)
                    self.assertTrue(self.entered.empty())
                    self.assertEqual(await self.take(self.admitted), NoCommand.INACTIVE)
                else:
                    _, gate = await self.take(self.entered)
                    gate.set_result(request.id)
                    self.assertEqual(await self.take(self.admitted), NoCommand.INACTIVE)
                self.assertFalse(self.sink)
        self.session._record = self.record
        fresh = self.req(3)
        self.session.submit(fresh)
        _, gate = await self.take(self.entered)
        gate.set_result(fresh.id)
        await self.take(self.admitted)
        self.assertEqual([r.request_id for r in self.sink], [fresh.id])

    async def test_repeated_auxiliary_samples_preserve_their_value_and_receipt(self):
        self.session.stop()
        self.gen = self.session.start(
            trigger="view",
            sources={"view": ("cam", 0), "instruction": ("operator", 0)},
            feedback=("joint", 0),
        )
        instruction = EvidenceSample(
            "instruction", SampleId("operator", 0, 1), "red", self.now
        )
        measured = MeasuredPosition("axis", SampleId("joint", 0, 1), 1.0, 1, self.now)

        def request(n, evidence, feedback):
            req = self.req(n)
            return replace(req, evidence=(*req.evidence, evidence), measured=feedback)

        first = request(1, instruction, measured)
        self.session.submit(first)
        _, gate = await self.take(self.entered)
        self.now += 1
        for evidence, feedback in (
            (replace(instruction, payload="blue"), measured),
            (replace(instruction, received_monotonic_ns=self.now), measured),
            (instruction, replace(measured, value=0.0)),
            (instruction, replace(measured, received_monotonic_ns=self.now)),
        ):
            self.assertEqual(
                self.session.submit(request(2, evidence, feedback)),
                NoCommand.INVALID_SAMPLE_IDENTITY,
            )
        self.assertIsNone(self.session.submit(request(2, instruction, measured)))
        gate.set_result(first.id)
        seq, _ = await self.take(self.entered)
        self.assertEqual(seq, 2)

    async def test_provider_cancellation_records_one_terminal_result(self):
        first = self.req(1)
        self.session.submit(first)
        _, gate = await self.take(self.entered)
        self.session.submit(self.req(2))
        gate.cancel()
        self.assertEqual(await self.take(self.admitted), NoCommand.PROVIDER_FAILED)
        seq, _ = await self.take(self.entered)
        self.assertEqual(seq, 2)
        self.assertFalse(self.sink)
        self.assertEqual(
            [e.phase for e in self.events if e.request_id == first.id],
            ["submitted", "result"],
        )

    async def test_submission_from_a_record_callback_never_runs_an_older_request_last(
        self,
    ):
        original = self.session._record

        def record(event):
            original(event)
            if event.phase == "submitted" and event.request_id.sequence == 1:
                self.session.submit(self.req(2))

        self.session._record = record
        self.assertEqual(self.session.submit(self.req(1)), NoCommand.SUPERSEDED)
        seq, gate = await self.take(self.entered)
        self.assertEqual(seq, 2)
        gate.set_result(self.req(2).id)
        await self.take(self.admitted)
        await self.take(self.admitted)
        self.assertEqual([r.request_id.sequence for r in self.sink], [2])

    async def test_pre_dispatch_expiry_or_stop_records_one_terminal_result(self):
        for seq, reason in enumerate((NoCommand.EXPIRED, NoCommand.INACTIVE), 1):
            with self.subTest(reason=reason):

                def record(event):
                    self.record(event)
                    if event.phase == "evaluated":
                        if reason is NoCommand.EXPIRED:
                            self.now = event.expires_ns
                        else:
                            self.session.stop()

                self.session._record = record
                req = self.req(seq)
                self.session.submit(req)
                _, gate = await self.take(self.entered)
                gate.set_result(req.id)
                self.assertEqual(await self.take(self.admitted), reason)
                self.assertTrue(self.admitted.empty())
                self.assertFalse(self.sink)
                self.assertEqual(
                    [e.phase for e in self.events if e.request_id == req.id],
                    ["submitted", "evaluated", "result"],
                )

    async def test_callback_failure_stops_session_and_settles_each_request(self):
        loop = asyncio.get_running_loop()
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        diagnostics = []
        loop.set_exception_handler(
            lambda _, context: diagnostics.append(context["exception"])
        )

        for phase, expected in (
            ("submitted", NoCommand.RECORDER_FAILED),
            ("evaluated", NoCommand.RECORDER_FAILED),
            ("sink", NoCommand.DISPATCH_FAILED),
            ("dispatched", None),
        ):
            with self.subTest(phase=phase):
                error = RuntimeError(phase)
                first = self.req(1)

                def record(event):
                    if event.phase == phase and event.request_id == first.id:
                        raise error
                    self.record(event)

                def sink(command):
                    self.sink.append(command)
                    if phase == "sink":
                        raise error

                self.session._record = record
                self.session._sink = sink
                rejected = self.session.submit(first)
                if phase == "submitted":
                    self.assertEqual(rejected, expected)
                else:
                    _, gate = await self.take(self.entered)
                    self.session.submit(self.req(2))
                    gate.set_result(first.id)
                    await self.take(self.admitted)
                await self.take(self.admitted)
                results = {
                    e.request_id.sequence: e.evaluation.result.outcome
                    for e in self.events
                    if e.request_id.generation == self.gen and e.phase == "result"
                }
                if expected is None:
                    self.assertIsInstance(results[1], JointCommand)
                else:
                    self.assertEqual(results[1], expected)
                if phase != "submitted":
                    self.assertEqual(results[2], NoCommand.INACTIVE)
                self.assertEqual(len(self.sink), int(phase in {"sink", "dispatched"}))
                self.assertEqual(diagnostics, [error])
                self.assertTrue(self.admitted.empty())
                self.assertEqual(self.session.submit(self.req(3)), NoCommand.INACTIVE)
                await self.take(self.admitted)
                self.sink.clear()
                diagnostics.clear()
                self.gen = self.start(0)

    async def test_stop_settles_pending_when_recording_current_result_fails(self):
        loop = asyncio.get_running_loop()
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        diagnostics = []
        loop.set_exception_handler(
            lambda _, context: diagnostics.append(context["exception"])
        )
        first = self.req(1)
        pending = self.req(2)
        error = RuntimeError("terminal recorder failed")
        attempts = []

        def record(event):
            if event.phase == "result":
                attempts.append(event.request_id)
                if event.request_id == first.id:
                    raise error
            self.record(event)

        self.session._record = record
        self.session.submit(first)
        await self.take(self.entered)
        self.session.submit(pending)
        self.session.stop()
        self.assertEqual(attempts, [first.id, pending.id])
        self.assertEqual(await self.take(self.admitted), NoCommand.INACTIVE)
        self.assertEqual(diagnostics, [error])
        self.assertFalse(self.sink)

    async def test_mismatched_completion(self):
        first = self.req(1)
        self.session.submit(first)
        _, gate = await self.take(self.entered)
        gate.set_result(self.req(2).id)
        self.assertEqual(await self.take(self.admitted), NoCommand.MISMATCHED_ANSWER)
        self.assertFalse(self.sink)

    async def test_slow_provider_expires_without_blocking_ingestion(self):
        self.session.submit(self.req(1))
        await self.take(self.entered)
        self.assertEqual(await self.take(self.admitted), NoCommand.EXPIRED)
        self.assertFalse(self.sink)

    async def test_active_and_pending_expire_while_provider_drains(self):
        self.complete_after_stop = True
        self.cancel_seen = asyncio.Event()
        first = self.req(1)
        self.session.submit(first)
        _, gate = await self.take(self.entered)
        try:
            self.session.submit(self.req(2))
            self.assertEqual(await self.take(self.admitted), NoCommand.EXPIRED)
            self.assertEqual(await self.take(self.admitted), NoCommand.EXPIRED)
            await asyncio.wait_for(self.cancel_seen.wait(), 1)
            fresh = self.req(3)
            self.session.submit(fresh)
            self.assertTrue(self.entered.empty())
            self.assertFalse(self.sink)
        finally:
            gate.set_result(first.id)
        sequence, gate = await self.take(self.entered)
        self.assertEqual(sequence, 3)
        gate.set_result(fresh.id)
        self.assertIsInstance(await self.take(self.admitted), JointCommand)
        results = [e.request_id.sequence for e in self.events if e.phase == "result"]
        self.assertEqual(results, [1, 2, 3])
        self.assertEqual([r.request_id for r in self.sink], [fresh.id])


if __name__ == "__main__":
    unittest.main()
