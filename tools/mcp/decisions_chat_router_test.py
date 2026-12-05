import asyncio
import base64
import copy
import io
import json
import unittest
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

import httpx2
from mcp.shared.memory import create_connected_server_and_client_session
from openai import AsyncOpenAI
from PIL import Image

from ai.inference.manifest import repo_root
from ai.models.decisions.client import DecisionError
from tools.decisions.tracking_replay import TrackingReplay, load_tracking_config
from tools.mcp.decisions_chat_router import DecisionsRequests
from tools.mcp.decisions_server import make_server
from tools.mcp.goal_chat import GoalChat
from tools.mcp.head_replay import HeadReplay
from tools.mcp.snapshot_observer import SnapshotObserver


class DecisionsRequestTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.route = "answer"
        self.confidence = 0.97
        self.motor_confidence = 0.97
        self.goal_config = load_tracking_config(
            repo_root()
            / "config/config_preset/example/decisions_tracking_hardware.pbtxt"
        )
        self.calls = []
        self.binding = None
        self.hold_motor = False
        self.release = asyncio.Event()
        self.delay = False
        self.entered = asyncio.Event()
        self.api = AsyncOpenAI(
            api_key="test",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handle)),
        )
        self.addAsyncCleanup(self.api.close)
        self.observer = SnapshotObserver()
        self.addAsyncCleanup(self.observer.aclose)
        self.requests = DecisionsRequests(self.api, self.observer)
        self.server = make_server(self.requests)

    async def handle(self, request):
        body = json.loads(request.content)
        op = request.url.path.split("/")[-1]
        self.calls.append(op)
        if op == "responses":
            self.assertFalse(body["store"])
            self.assertNotIn("tools", body)
            self.answer_input = body["input"]
            answer = "A servo uses feedback."
            if isinstance(body["input"], list) and isinstance(
                body["input"][-1]["content"], list
            ):
                answer = "The red mug is on the right."
            if "text" in body:
                self.calls[-1] = "binding"
                self.assertTrue(body["text"]["format"]["strict"])
                answer = json.dumps({"target": self.binding})
            return httpx2.Response(
                200,
                json={
                    "id": "reply",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": answer,
                                }
                            ],
                        }
                    ],
                },
            )
        if self.delay:
            self.entered.set()
            await asyncio.Event().wait()
        (question,) = body["questions"]
        labels = [c["value"] for c in question["choices"]]
        self.assertEqual(body["model"], "gpt-6-luna")
        self.parts = body["input"][0]["content"]
        choice = self.route
        self.labels = labels
        if question["name"] == "target_location":
            self.calls[-1] = "motor"
            encoded = self.parts[1]["image_url"].split(",")[1]
            image = Image.open(io.BytesIO(base64.b64decode(encoded)))
            color = {"red mug": (207, 51, 44), "blue mug": (37, 77, 165)}.get(
                self.parts[3]["text"]
            )
            choice = next(
                (
                    label
                    for label, x in (("target_left", 60), ("target_right", 248))
                    if image.getpixel((x, 90)) == color
                ),
                "missing",
            )
            if self.hold_motor:
                self.entered.set()
                try:
                    await self.release.wait()
                except asyncio.CancelledError:
                    await self.release.wait()
        ans = {
            "type": "choice",
            "name": question["name"],
            "choice": choice,
            "confidence": (
                self.motor_confidence
                if question["name"] == "target_location"
                else self.confidence
            ),
            "probabilities": [
                {"value": k, "probability": float(k == choice)} for k in labels
            ],
        }
        if self.route == "refusal":
            ans.update(type="refusal")
        return httpx2.Response(
            200,
            json={
                "model": body["model"],
                "answers": [ans],
                "usage": {"total_tokens": 9},
            },
        )

    async def test_chat_retargets_and_stops_while_frames_are_in_flight(self):
        root = repo_root()
        config = load_tracking_config(
            root / "config/config_preset/example/decisions_tracking_simulation.pbtxt"
        )
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = 3000
        settings.max_receipt_age_ms = 3500
        trace = json.loads((root / "tools/decisions/tracking_trace.json").read_text())
        position, frame, _, reply = trace["events"][:4]
        trace.pop("goal")
        trace["events"] = []
        for sequence in range(1, 5):
            for sample in (position, frame):
                event = copy.deepcopy(sample)
                stamp = event["at_ns"] + (sequence - 1) * 500_000_000
                event["at_ns"] = stamp
                event["packet"]["sample_metadata"].update(
                    sequence=sequence, host_receipt_steady_ns=stamp
                )
                trace["events"].append(event)

        entered = asyncio.Queue()
        received = []

        intents = iter(
            [
                "set_goal",
                "set_goal",
                "stop_goal",
                "goal_status",
            ]
        )

        async def handle(request):
            body = json.loads(request.content)
            if request.url.path.endswith("/responses"):
                return await self.handle(request)
            if body["questions"][0]["name"] != "next_action":
                self.route = next(intents)
                return await self.handle(request)
            target = next(
                item["text"].removeprefix("Operator instruction: ")
                for item in body["input"][0]["content"]
                if item["type"] == "input_text"
            )
            self.assertNotIn(target, body["questions"][0]["instructions"])
            received.append(target)
            entered.put_nowait(target)
            if len(received) != 2:
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    pass
            return httpx2.Response(
                200, json={"model": settings.model, "answers": [reply["answer"]]}
            )

        async with AsyncOpenAI(
            api_key="test",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
        ) as api:
            tracking = GoalChat(
                lambda: nullcontext(TrackingReplay(config, trace)), config
            )
            requests = DecisionsRequests(api, self.observer, goals=tracking)
            try:
                async with create_connected_server_and_client_session(
                    make_server(requests)
                ) as client:

                    async def turn(seq, text):
                        result = await client.call_tool(
                            "request_decision", {"sequence": seq, "text": text}
                        )
                        self.assertFalse(result.isError)
                        return result.structuredContent

                    first = "Keep an eye on the red mug"
                    second = "Switch over to the blue bottle"
                    self.assertEqual((await turn(1, first))["goal"], first)
                    self.assertEqual(await asyncio.wait_for(entered.get(), 2), first)
                    self.assertEqual((await turn(2, second))["goal"], second)
                    self.assertEqual((await turn(2, second))["goal_revision"], 2)
                    self.assertEqual(await asyncio.wait_for(entered.get(), 2), second)
                    self.assertEqual(await asyncio.wait_for(entered.get(), 2), second)
                    self.assertEqual(
                        (await turn(3, "Track the red mug but keep the head still"))[
                            "route"
                        ],
                        "stop_goal",
                    )
                    rows = await asyncio.wait_for(tracking.task, 3)
                    status = await turn(4, "What was the last tracking result?")
                    self.assertEqual(status["reply"], "Observation source closed.")
                    self.assertEqual(status["last_result"]["outcome"], "inactive")
            finally:
                await tracking.close()

        self.assertEqual(received, [first, second, second])
        self.assertEqual(
            [row["outcome"] for row in rows],
            ["inactive", "command", "inactive", "inactive"],
        )
        self.assertEqual([row["goal_revision"] for row in rows], [1, 2, 2, 3])
        self.assertEqual(
            [row["goal"] for row in rows],
            [first, second, second, None],
        )
        self.assertEqual(
            [row["command_rad"] is not None for row in rows],
            [False, True, False, False],
        )

    async def test_stop_preempts_an_unrelated_busy_turn(self):
        replay = Mock(goal_revision=1, goal="red mug")

        async def play(api):
            await asyncio.Future()

        replay.run = play
        tracking = GoalChat(lambda: nullcontext(replay), self.goal_config)
        self.addAsyncCleanup(tracking.close)
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        self.route = "set_goal"
        async with create_connected_server_and_client_session(
            make_server(requests)
        ) as client:
            await client.call_tool(
                "request_decision", {"sequence": 1, "text": "Track the red mug"}
            )
            replay.set_goal.assert_called_with(
                "Track the red mug", single_step=False, context=()
            )
            self.delay = True
            pending = asyncio.create_task(
                client.call_tool(
                    "request_decision", {"sequence": 2, "text": "What is a servo?"}
                )
            )
            await asyncio.wait_for(self.entered.wait(), 2)
            self.delay = False
            self.route = "answer"
            rejected = await client.call_tool(
                "request_decision", {"sequence": 3, "text": "How do I stop tracking?"}
            )
            self.assertTrue(rejected.isError)
            self.assertFalse(pending.done())
            self.route = "stop_goal"
            args = {"sequence": 3, "text": "We are done following it."}
            result = await asyncio.wait_for(
                client.call_tool("request_decision", args), 2
            )
            self.assertEqual(result.structuredContent["route"], "stop_goal")
            self.assertEqual((await pending).structuredContent["outcome"], "cancelled")
            tracking.replay.set_goal.assert_called_with(None)
            retry = await client.call_tool("request_decision", args)
            self.assertEqual(result.structuredContent, retry.structuredContent)
        self.assertEqual(self.calls, ["decisions"] * 4)

    async def test_cancelled_interruption_consumes_turn_in_order(self):
        for cancel_at in ("routing", "route_selected", "stop_applied"):
            with self.subTest(cancel_at=cancel_at):
                requests = DecisionsRequests(
                    self.api, self.observer, goals=GoalChat(None, self.goal_config)
                )
                requests.goals.stop = Mock(wraps=requests.goals.stop)
                entered = asyncio.Event()
                interrupt_entered = asyncio.Event()
                release = asyncio.Event()

                async def classify(text, report, replay, history):
                    if report["sequence"] == 1:
                        entered.set()
                        await release.wait()
                    if report["sequence"] == 2:
                        interrupt_entered.set()
                        if cancel_at == "routing":
                            await release.wait()
                        elif cancel_at == "route_selected":
                            asyncio.get_running_loop().call_soon(interrupt.cancel)
                    report["route"] = (
                        "stop_goal" if report["sequence"] == 2 else "clarify"
                    )
                    return {}

                requests.classify = classify
                first = asyncio.create_task(requests.request("First", 1))
                await asyncio.wait_for(entered.wait(), 1)
                interrupt = asyncio.create_task(requests.request("Stop.", 2))
                if cancel_at == "stop_applied":
                    interrupted = asyncio.Event()
                    stop = requests.stop

                    def stop_and_cancel(sequence):
                        stop(sequence)
                        interrupted.set()
                        interrupt.cancel()

                    requests.stop = stop_and_cancel
                    await asyncio.wait_for(interrupted.wait(), 1)
                elif cancel_at == "routing":
                    await asyncio.wait_for(interrupt_entered.wait(), 1)
                    interrupt.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await interrupt
                retry = await requests.request("Stop.", 2)
                self.assertEqual(
                    retry["outcome"],
                    "completed" if cancel_at == "stop_applied" else "cancelled",
                )
                if cancel_at != "stop_applied":
                    requests.goals.stop.assert_not_called()
                    self.assertFalse(first.done())

                    async def choose_stop(text, report, replay, history):
                        report["route"] = "stop_goal"
                        return {}

                    requests.classify = choose_stop
                next_turn = await asyncio.wait_for(requests.request("Stop again", 3), 1)
                self.assertEqual(next_turn["sequence"], 3)
                first_receipt = await first
                self.assertEqual(
                    (first_receipt["sequence"], first_receipt["outcome"]),
                    (1, "cancelled"),
                )
                self.assertEqual(
                    [turn["message"] for turn in requests.history],
                    ["First", "Stop.", "Stop again"],
                )

    async def test_cancel_after_regular_stop_keeps_committed_receipt(self):
        tracking = GoalChat(None, self.goal_config)
        self.route = "stop_goal"
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        applied = asyncio.Event()
        release = asyncio.Event()
        dispatch = requests.dispatch
        tracking.stop = Mock(wraps=tracking.stop)

        async def wait_after_stop(*args):
            reply = await dispatch(*args)
            applied.set()
            await release.wait()
            return reply

        requests.dispatch = wait_after_stop
        task = asyncio.create_task(requests.request("Stop.", 1))
        try:
            await asyncio.wait_for(applied.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            release.set()
        receipt = await requests.request("Stop.", 1)
        self.assertEqual(
            (receipt["outcome"], receipt["reply"]), ("completed", "Goal stopped.")
        )
        tracking.stop.assert_called_once()

    async def test_failed_interrupt_reports_usage_and_allows_new_stop(self):
        requests = DecisionsRequests(
            self.api, self.observer, goals=GoalChat(None, self.goal_config)
        )
        entered = asyncio.Event()

        async def classify(text, report, replay, history):
            if report["sequence"] == 1:
                entered.set()
                await asyncio.Future()
            if report["sequence"] == 2:
                report["routing"] = {"request_id": "failed-request", "tokens": 7}
                raise DecisionError("malformed_response")
            report["route"] = "stop_goal"
            return {}

        requests.classify = classify
        first = asyncio.create_task(requests.request("First", 1))
        await asyncio.wait_for(entered.wait(), 1)
        failed = await requests.request("Stop", 2)
        self.assertEqual(failed["outcome"], "failed")
        self.assertEqual(
            failed["routing"], {"request_id": "failed-request", "tokens": 7}
        )
        self.assertEqual(await requests.request("Stop", 2), failed)
        self.assertEqual(
            (await requests.request("Stop again", 3))["route"], "stop_goal"
        )
        self.assertEqual((await first)["outcome"], "cancelled")

    async def test_earlier_answer_retains_history_at_admission(self):
        requests = DecisionsRequests(
            self.api, self.observer, goals=GoalChat(None, self.goal_config)
        )
        for sequence in range(1, 5):
            await requests.request(f"Earlier question {sequence}", sequence)
        entered = asyncio.Event()
        release = asyncio.Event()
        original = requests.classify

        async def classify(text, report, replay, history):
            if report["sequence"] == 5:
                entered.set()
                await release.wait()
                return await original(text, report, replay, history)
            raise DecisionError("malformed_response")

        requests.classify = classify
        answer = asyncio.create_task(requests.request("Answer this first.", 5))
        await asyncio.wait_for(entered.wait(), 1)
        try:
            failed = await requests.request("Later message", 6)
            self.assertEqual(failed["outcome"], "failed")
        finally:
            release.set()
        self.assertEqual((await answer)["route"], "answer")
        expected = [f"Earlier question {i}" for i in range(1, 5)]
        self.assertEqual(
            [turn["message"] for turn in self.parts[0]["data"]["previous_turns"]],
            expected,
        )
        self.assertEqual(
            [part["content"] for part in self.answer_input if part["role"] == "user"],
            [*expected, "Answer this first."],
        )

    async def test_read_camera_and_joint_without_activating_motion(self):
        trace = json.loads(
            (repo_root() / "tools/decisions/tracking_trace.json").read_text()
        )
        trace.pop("goal")
        trace["events"] = trace["events"][:2]
        replay = TrackingReplay(self.goal_config, trace)
        goals = GoalChat(lambda: nullcontext(replay), self.goal_config)
        self.addAsyncCleanup(goals.close)
        self.route = "observe"
        router = DecisionsRequests(self.api, None, goals=goals)
        report = await router.request(
            "What can the camera see and how far is the head turned?", 1
        )
        self.assertEqual(report["outcome"], "completed")
        self.assertEqual(self.calls, ["decisions", "responses"])
        self.assertNotIn("status", self.labels)
        self.assertAlmostEqual(report["observation"]["encoder"]["position_rad"], 0.2)
        self.assertEqual(self.answer_input[-1]["content"][-1]["type"], "input_image")
        self.assertIsNone(replay.goal)
        self.assertTrue(all(row["command_rad"] is None for row in replay.rows.values()))

    async def test_goal_preserves_the_requested_behavior_and_advertises_actions(self):
        tracking = GoalChat(None, self.goal_config)
        tracking.start_goal = AsyncMock(return_value="accepted")
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        for seq, (route, goal) in enumerate(
            (
                ("set_goal", "Keep the apple in the left third."),
                ("act_once", "Pan right by one step."),
            ),
            1,
        ):
            self.route = route
            report = await requests.request(goal, seq)
            self.assertEqual(report["route"], route)
            call = tracking.start_goal.await_args
            self.assertEqual(call.args[0], goal)
            self.assertEqual(call.kwargs["single_step"], route == "act_once")
            caps = self.parts[0]["data"]["capabilities"]
            self.assertAlmostEqual(caps["actions"]["pan_right"]["step_rad"], 0.1)
        self.route = "unsupported"
        self.assertEqual(
            (await requests.request("Pick up the apple", 3))["route"], "unsupported"
        )
        self.assertEqual(tracking.start_goal.await_count, 2)

    async def test_timed_out_bag_open_never_activates_goal(self):
        opened = closed = 0
        max_active = 0

        @asynccontextmanager
        async def open_replay():
            nonlocal opened, closed, max_active
            opened += 1
            max_active = max(max_active, opened - closed)
            try:
                await asyncio.Future()
                yield
            finally:
                closed += 1

        tracking = GoalChat(open_replay, self.goal_config)
        requests = DecisionsRequests(
            self.api, self.observer, deadline=0.05, goals=tracking
        )
        self.route = "set_goal"
        for seq in range(1, 4):
            result = await requests.request("Track a mug", seq)
            self.assertEqual(result["outcome"], "timeout")
        await tracking.close()
        self.assertEqual((opened, closed, max_active), (3, 3, 1))
        self.assertIsNone(tracking.replay)

    async def test_keep_still_preempts_open_and_retry_requires_a_named_object(self):
        opening = asyncio.Event()

        @asynccontextmanager
        async def open_replay():
            opening.set()
            await asyncio.Future()
            yield

        tracking = GoalChat(open_replay, self.goal_config)
        self.addAsyncCleanup(tracking.close)
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        self.route = "set_goal"
        start = asyncio.create_task(requests.request("Track the mug", 1))
        await asyncio.wait_for(opening.wait(), 2)
        self.route = "stop_goal"
        veto = await asyncio.wait_for(
            requests.request("Could you please keep the camera still?", 2), 2
        )
        self.assertEqual(veto["route"], "stop_goal")
        self.assertEqual((await start)["outcome"], "cancelled")
        self.assertEqual(
            await requests.request("Could you please keep the camera still?", 2), veto
        )
        self.route = "goal_status"
        status = await requests.request("Tracking status", 3)
        self.assertEqual(
            (status["outcome"], status["reply"]), ("completed", "No active goal.")
        )
        self.route = "clarify"
        self.assertEqual((await requests.request("Track the", 4))["route"], "clarify")
        self.assertIsNone(tracking.replay)
        self.assertEqual(
            self.calls,
            ["decisions"] * 4,
        )

    async def test_cancelling_a_just_activated_goal_clears_it(self):
        replay = Mock(goal_revision=1, run=AsyncMock())
        tracking = GoalChat(lambda: nullcontext(replay), self.goal_config)
        self.addAsyncCleanup(tracking.close)
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)

        def set_goal(target, **kwargs):
            if target is not None:
                requests.stop(1)

        self.route = "set_goal"
        replay.set_goal.side_effect = set_goal
        result = await requests.request("Track a mug", 1)
        self.assertEqual(result["outcome"], "cancelled")
        replay.set_goal.assert_called_with(None)

    async def test_goal_routing_uses_its_configured_inclusive_threshold(self):
        settings = self.goal_config.ai.models.single_models[0].decisions_config
        settings.min_route_confidence = 0.7
        requests = DecisionsRequests(
            self.api, self.observer, goals=GoalChat(None, self.goal_config)
        )
        self.route = "goal_status"
        self.confidence = 0.69
        self.assertEqual(
            (await requests.request("Report goal status", 1))["route"], "clarify"
        )
        self.confidence = 0.7
        self.assertEqual(
            (await requests.request("Report goal status", 2))["route"], "goal_status"
        )

    async def test_stop_depends_on_the_validated_capability(self):
        tracking = GoalChat(None, self.goal_config)
        tracking.replay = Mock(goal="mug")
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        self.route = "stop_goal"
        self.confidence = 0.6
        result = await requests.request("Stop tracking", 1)
        self.assertEqual(result["outcome"], "low_confidence")
        tracking.replay.set_goal.assert_not_called()
        self.confidence = 0.97
        result = await requests.request("Stop.", 2)
        self.assertEqual(result["routing"]["candidate"], "stop_goal")
        self.assertEqual(self.parts[-1]["text"], "Stop.")
        self.assertEqual(self.parts[0]["data"]["active_goal"], "mug")
        tracking.replay.set_goal.assert_called_once_with(None)
        result = await self.requests.request("Stop.", 1)
        self.assertNotIn("stop_goal", self.labels)
        self.assertEqual(result["outcome"], "failed")

    async def test_offered_capabilities_depend_only_on_session_mode(self):
        tracking = DecisionsRequests(
            self.api, self.observer, goals=GoalChat(None, self.goal_config)
        )
        head = DecisionsRequests(self.api, self.observer, replay=HeadReplay.load())
        base = {"answer", "status", "clarify", "unsupported"}
        self.route = "clarify"
        for requests, extra in (
            (self.requests, set()),
            (tracking, {"set_goal", "act_once", "stop_goal", "goal_status", "observe"}),
            (head, {"head", "scene"}),
        ):
            for sequence, text in enumerate(
                ("Tracking status", "Follow the mug.", "Please keep the camera still."),
                1,
            ):
                self.calls.clear()
                result = await requests.request(text, sequence)
                self.assertEqual(set(self.labels), base | extra)
                self.assertEqual(self.parts[-1]["text"], text)
                self.assertEqual(result["route"], "clarify")
                self.assertEqual(self.calls, ["decisions"])

    async def test_status_retry_keeps_original_feedback(self):
        tracking = GoalChat(None, self.goal_config)
        row = {"outcome": "command", "next_measured_feedback": None}
        tracking.replay = Mock(rows={1: row}, goal="mug")
        tracking.task = asyncio.get_running_loop().create_future()
        self.addCleanup(tracking.task.cancel)
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        self.route = "goal_status"
        first = await requests.request("Tracking status", 1)
        self.assertEqual(first["routing"]["candidate"], "goal_status")
        row["next_measured_feedback"] = {"sequence": 8}
        retry = await requests.request("Tracking status", 1)
        self.assertEqual(retry["turn_id"], first["turn_id"])
        self.assertIsNone(retry["last_result"]["next_measured_feedback"])

    async def test_mcp_routes_whole_request_and_retries(self):
        async with create_connected_server_and_client_session(self.server) as client:
            (tool,) = (await client.list_tools()).tools
            self.assertEqual(tool.name, "request_decision")
            self.assertTrue(tool.annotations.openWorldHint)
            for seq, (text, route, outcome) in enumerate(
                [
                    ("How does a servo work?", "answer", "completed"),
                    ("What is running?", "status", "unavailable"),
                    ("Look at it.", "clarify", "completed"),
                    ("Lift the mug.", "unsupported", "completed"),
                    ("Try this again.", "refusal", "refused"),
                ],
                1,
            ):
                self.route = route
                self.calls.clear()
                args = {"text": text, "sequence": seq}
                result = await client.call_tool(tool.name, args)
                self.assertFalse(result.isError)
                data = result.structuredContent
                self.assertEqual(data["outcome"], outcome)
                self.assertEqual(data["route"], None if route == "refusal" else route)
                self.assertEqual(self.parts[-1]["text"], text)
                self.assertEqual(
                    self.calls,
                    ["decisions"] + (["responses"] if route == "answer" else []),
                )
                self.calls.clear()
                duplicate = await client.call_tool(tool.name, args)
                self.assertEqual(duplicate.structuredContent, data)
                self.assertEqual(self.calls, [])
            self.assertTrue(
                (
                    await client.call_tool(tool.name, {"text": "wrong", "sequence": 1})
                ).isError
            )
            self.assertTrue(
                (
                    await client.call_tool(
                        tool.name, {"text": "a", "sequence": 6, "config": "/tmp"}
                    )
                ).isError
            )

    async def test_status_quality_and_invalid_choices(self):
        observed = await self.observer.get_runtime_status()
        self.route = "status"
        observed.update(
            status_code="OK",
            availability="fresh",
            instance_id="run1",
            snapshot_sequence=5,
            snapshot_age_seconds=0.5,
            data={
                "phase": "running",
                "processes": [{"node_name": "camera"}],
                "tracked_process_count": 1,
            },
        )
        self.observer.get_runtime_status = AsyncMock(return_value=observed)
        data = await self.requests.request("What is running?", 1)
        self.assertIn("camera", data["reply"])
        self.assertEqual(data["observation"]["instance_id"], "run1")
        observed["availability"] = "stale"
        self.assertEqual((await self.requests.request("Now?", 2))["outcome"], "stale")
        self.confidence = 0.79
        data = await self.requests.request("Look at it.", 3)
        self.assertEqual(
            (data["route"], data["outcome"]), ("clarify", "low_confidence")
        )
        self.route = "unknown"
        self.assertEqual(
            (await self.requests.request("Again.", 4))["outcome"], "failed"
        )
        self.assertNotIn("responses", self.calls)

    async def test_expired_routing_result_returns_timeout_without_motion(self):
        self.route = "head"
        with patch(f"{DecisionsRequests.__module__}.time") as clock:
            clock.monotonic.return_value = 0

            async def late_route(request):
                response = await self.handle(request)
                clock.monotonic.return_value = 20
                return response

            async with AsyncOpenAI(
                api_key="test",
                max_retries=0,
                http_client=httpx2.AsyncClient(
                    transport=httpx2.MockTransport(late_route)
                ),
            ) as api:
                replay = HeadReplay.load()
                requests = DecisionsRequests(api, self.observer, replay=replay)
                text = "Look at the red mug."
                receipt = await requests.request(text, 1)
                self.assertEqual(receipt["outcome"], "timeout")
                self.assertEqual(await requests.request(text, 1), receipt)
                self.assertFalse(replay.commands)
                self.assertEqual(self.calls, ["decisions"])

    async def test_tracking_followup_retains_only_the_displayed_status(self):
        tracking = GoalChat(None, self.goal_config)
        tracking.task = asyncio.get_running_loop().create_future()
        tracking.task.set_result(None)
        tracking.replay = Mock(
            goal=None, rows={1: {"outcome": "inactive", "private": "row-id"}}
        )
        requests = DecisionsRequests(self.api, self.observer, goals=tracking)
        self.route = "goal_status"
        status = await requests.request("How is tracking going?", 1)
        self.assertEqual(status["reply"], "Observation source closed.")
        self.route = "answer"
        await requests.request("What did you just say had finished?", 2)
        self.assertIn(
            {"role": "assistant", "content": status["reply"]}, self.answer_input
        )
        self.assertNotIn("row-id", json.dumps(self.answer_input))

    async def test_replay_followup_retains_displayed_reply(self):
        self.requests.bind_replay(HeadReplay.load())
        self.route = "scene"
        first = await self.requests.request("What do you see?", 1)
        self.route = "answer"
        await self.requests.request("What color did you just mention?", 2)
        self.assertIn(
            {"role": "assistant", "content": first["reply"]}, self.answer_input
        )

    async def test_stop_settles_before_cancelled_provider_drains(self):
        entered = asyncio.Event()
        release = asyncio.Event()
        cleanup_interrupted = asyncio.Event()

        async def slow_route(request):
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cleanup_interrupted.set()
                    raise
            return await self.handle(request)

        async with AsyncOpenAI(
            api_key="test",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(slow_route)),
        ) as api:
            requests = DecisionsRequests(api, self.observer, replay=HeadReplay.load())
            task = asyncio.create_task(requests.request("Where is the mug?", 1))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                worker = requests.active
                self.assertEqual(requests.stop(1), "stopped")
                result = await asyncio.wait_for(asyncio.shield(task), 1)
                self.assertEqual(result["outcome"], "cancelled")
                self.assertIsNone(requests.active)
                self.assertFalse(cleanup_interrupted.is_set())
                self.assertFalse(worker.done())
            finally:
                release.set()
                await task
                await asyncio.gather(worker, return_exceptions=True)

    async def test_status_followup_uses_the_displayed_processes(self):
        observed = await self.observer.get_runtime_status()
        observed.update(
            availability="fresh",
            instance_id="private-instance",
            snapshot_age_seconds=0.5,
            data={
                "phase": "running",
                "processes": [
                    {"node_name": "camera"},
                    {"node_name": "tracker", "pid": 987654},
                ],
                "tracked_process_count": 2,
            },
        )
        self.observer.get_runtime_status = AsyncMock(return_value=observed)
        self.route = "status"
        first = await self.requests.request("What is running?", 1)
        self.route = "answer"
        await self.requests.request("Which process did you list second?", 2)
        history = self.parts[0]["data"]["previous_turns"]
        self.assertIn("camera, tracker", first["reply"])
        self.assertEqual(history[0]["reply"], first["reply"])
        self.assertIn(
            {"role": "assistant", "content": first["reply"]}, self.answer_input
        )
        sent = json.dumps([history, self.answer_input])
        self.assertNotIn("private-instance", sent)
        self.assertNotIn("987654", sent)

    async def test_unparseable_provider_json_keeps_failed_receipt_on_retry(self):
        async def malformed(request):
            return httpx2.Response(
                200,
                content=b"[" * 3000 + b"]" * 3000,
                headers={"content-type": "application/json"},
            )

        async with AsyncOpenAI(
            api_key="test",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(malformed)),
        ) as api:
            requests = DecisionsRequests(api, self.observer)
            result = await requests.request("What is a servo?", 1)
            self.assertEqual(result["outcome"], "failed")
            self.assertTrue(result["reply"])
            self.assertEqual(await requests.request("What is a servo?", 1), result)

    async def test_status_finishing_at_deadline_times_out(self):
        self.route = "status"
        observed = await self.observer.get_runtime_status()
        with patch(f"{DecisionsRequests.__module__}.time") as clock:
            clock.monotonic.return_value = 0

            async def delayed_status():
                clock.monotonic.return_value = self.requests.deadline
                return observed

            self.observer.get_runtime_status = delayed_status
            result = await self.requests.request("Status?", 1)
        self.assertEqual(result["outcome"], "timeout")
        self.assertEqual(await self.requests.request("Status?", 1), result)

    async def test_caller_cancelled_in_completion_tick_consumes_cancelled_turn(self):
        async def finish(*args):
            asyncio.get_running_loop().call_soon(task.cancel)
            return "answer"

        self.requests.dispatch = finish
        task = asyncio.create_task(self.requests.request("Question", 1))
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(
            (await self.requests.request("Question", 1))["outcome"], "cancelled"
        )

    async def test_timeout_settles_before_routing_provider_drains(self):
        entered = asyncio.Event()
        cancelled = asyncio.Event()
        release = asyncio.Event()

        async def slow_route(request):
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
            return await self.handle(request)

        async with AsyncOpenAI(
            api_key="test",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(slow_route)),
        ) as api:
            requests = DecisionsRequests(api, self.observer, deadline=0.1)
            task = asyncio.create_task(requests.request("What is a servo?", 1))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                worker = requests.active
                await asyncio.wait_for(cancelled.wait(), 2)
                result = await asyncio.wait_for(asyncio.shield(task), 1)
                self.assertEqual(result["outcome"], "timeout")
            finally:
                release.set()
                await task
            await asyncio.gather(worker, return_exceptions=True)
            self.assertEqual(self.calls, ["decisions"])
            self.assertIsNone(result["route"])
            self.assertEqual(await requests.request("What is a servo?", 1), result)

    async def test_timeout_cancellation_and_overlap(self):
        self.delay = True
        self.requests.deadline = 0.05
        self.assertEqual(
            (await self.requests.request("First", 1))["outcome"], "timeout"
        )
        self.entered.clear()
        self.requests.deadline = 2
        active = asyncio.create_task(self.requests.request("Second", 2))
        await asyncio.wait_for(self.entered.wait(), 1)
        with self.assertRaises(ValueError):
            await self.requests.request("Second", 2)
        active.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await active
        self.assertEqual(
            (await self.requests.request("Second", 2))["outcome"], "cancelled"
        )
        self.assertEqual(self.calls, ["decisions", "decisions"])

    async def test_mcp_replay_labeled_turns(self):
        replay = HeadReplay.load()
        self.requests.bind_replay(replay)
        async with create_connected_server_and_client_session(
            make_server(self.requests)
        ) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertEqual(names, {"request_decision", "stop_decision"})
            for seq, (text, route, position, bound) in enumerate(
                [
                    ("Look at the red mug.", "head", 0.1, "red mug"),
                    ("Tell me where the mug is, don't move.", "scene", None, None),
                    ("Face the blue mug.", "head", -0.1, "blue mug"),
                    ("Look at the green bottle.", "head", None, "green bottle"),
                    ("Can you look left?", "clarify", None, None),
                    ("Lift the mug.", "unsupported", None, None),
                ],
                1,
            ):
                self.route = route
                self.calls.clear()
                self.binding = bound
                before = len(replay.commands)
                args = {"sequence": seq, "text": text}
                result = (
                    await client.call_tool("request_decision", args)
                ).structuredContent
                self.assertEqual(result["route"], route)
                self.assertEqual(
                    len(replay.commands) - before, int(position is not None)
                )
                self.assertEqual(
                    result.get("replay_command", {}).get("radians"), position
                )
                if position is not None:
                    command = replay.commands[-1]
                    self.assertEqual(command.request_id.run, result["turn_id"])
                    self.assertEqual(command.request_id.config, replay.config_id)
                elif route == "head":
                    self.assertEqual(result["outcome"], "no_command")
                if route == "scene":
                    self.assertEqual(
                        result["reply"],
                        "Synthetic camera replay\n\nThe red mug is on the right.",
                    )
                    self.assertEqual(
                        self.answer_input[-1]["content"][1]["image_url"],
                        replay.image_url,
                    )
                self.assertEqual(
                    self.calls,
                    ["decisions"]
                    + {"scene": ["responses"], "head": ["binding", "motor"]}.get(
                        route, []
                    ),
                )
                self.calls.clear()
                repeat = await client.call_tool("request_decision", args)
                self.assertEqual(repeat.structuredContent, result)
                self.assertEqual(self.calls, [])

    async def test_replay_reports_admission_failures(self):
        loop = asyncio.get_running_loop()
        diagnostics = []
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        loop.set_exception_handler(lambda loop, context: diagnostics.append(context))
        for stage, outcome, reply in (
            ("evaluated", "recorder_failed", "recording failed before dispatch"),
            ("sink", "dispatch_failed", "Command delivery is unknown"),
        ):
            with self.subTest(stage=stage):
                replay = HeadReplay.load()
                session = replay.adapter.session

                def failing_session(*, record, sink, **options):
                    def observe(event):
                        if stage == event.phase:
                            raise RuntimeError("recorder unavailable")
                        record(event)

                    def dispatch(result):
                        if stage == "sink":
                            raise RuntimeError("sink unavailable")
                        sink(result)

                    return session(record=observe, sink=dispatch, **options)

                replay.adapter.session = failing_session
                trace = {"turn_id": "demo", "sequence": 1}
                message = await asyncio.wait_for(
                    replay.step("red mug", trace, self.api, lambda: True), 2
                )
                self.assertEqual(trace["outcome"], outcome)
                self.assertIn(reply, message)
                self.assertNotIn("replay_command", trace)
        self.assertEqual(len(diagnostics), 2)

    async def test_replay_guards_and_freeform_target(self):
        replay = HeadReplay.load()
        self.requests.bind_replay(replay)
        self.route = "head"
        for seq, text in enumerate(
            (
                "Look at it.",
                "Tell me where it is, don't move.",
                "Don't point the head toward the mug.",
            ),
            1,
        ):
            report = await self.requests.request(text, seq)
            self.assertEqual(report["outcome"], "unbound_target")
            self.assertIn("head", self.labels)
            self.assertFalse(replay.commands)
        text = "Please aim your gaze toward the blue mug for me."
        for seq, target in enumerate((None, "red mug", "blue mug"), 4):
            self.binding = target
            result = await self.requests.request(text, seq)
            if target == "blue mug":
                self.assertEqual(result["replay_command"]["radians"], -0.1)
            else:
                self.assertEqual(result["outcome"], "unbound_target")
                self.assertFalse(replay.commands)
        empty = HeadReplay(
            replay.adapter,
            replay.config_id,
            replay.question,
            replay.joint,
            Image.new("RGB", (320, 180)),
            0.0,
        )
        self.requests.bind_replay(empty)
        report = await self.requests.request("Look at the blue mug.", 7)
        self.assertEqual(report["motor"]["choice"], "missing")
        self.assertFalse(empty.commands)
        self.binding = "green bottle"
        self.motor_confidence = 0.77
        report = await self.requests.request("Look at the green bottle.", 8)
        self.assertEqual(report["outcome"], "low_confidence")
        self.assertIn("uncertain", report["reply"])
        self.assertNotIn("missing", report["reply"])
        self.assertFalse(empty.commands)

    async def test_still_request_needs_valid_motion_intent_and_target(self):
        replay = HeadReplay.load()
        self.requests.bind_replay(replay)
        self.binding = None
        text = "Keep the head still and tell me where the red mug is."
        self.route = "head"
        rejected = await self.requests.request(text, 1)
        self.assertIn("head", self.labels)
        self.assertEqual(rejected["outcome"], "unbound_target")
        self.assertEqual(self.calls, ["decisions", "binding"])
        self.assertFalse(replay.commands)

        self.calls.clear()
        self.route = "scene"
        visual = await self.requests.request(text, 2)
        self.assertIn("red mug", visual["reply"])
        self.assertEqual(self.calls, ["decisions", "responses"])
        self.assertFalse(replay.commands)

        self.route = "head"
        self.binding = "red mug"
        motion = await self.requests.request(
            "Please still point your head at the red mug.", 3
        )
        self.assertEqual(motion["replay_command"], {"joint": "pan", "radians": 0.1})
        self.assertEqual(len(replay.commands), 1)

    async def test_stop_and_rebind_reject_late_motor_results(self):
        old = HeadReplay.load()
        self.requests.bind_replay(old)
        self.route, self.hold_motor, self.binding = "head", True, "red mug"
        async with create_connected_server_and_client_session(
            make_server(self.requests)
        ) as client:
            args = {"sequence": 1, "text": "Look at the red mug."}
            pending = asyncio.create_task(client.call_tool("request_decision", args))
            await asyncio.wait_for(self.entered.wait(), 2)
            duplicate = await client.call_tool("request_decision", args)
            self.assertTrue(duplicate.isError)
            stop = await client.call_tool("stop_decision", {"sequence": 1})
            self.assertEqual(stop.structuredContent["status"], "stopped")
            self.release.set()
            self.assertEqual((await pending).structuredContent["outcome"], "cancelled")
            await client.call_tool("stop_decision", {"sequence": 2})
            args["sequence"] = 2
            self.assertEqual(
                (await client.call_tool("request_decision", args)).structuredContent[
                    "outcome"
                ],
                "cancelled",
            )
        fixture = (
            repo_root() / "config/config_preset/example/decisions_head_replay.pbtxt"
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "new.pbtxt"
            path.write_text(
                fixture.read_text().replace(
                    "position_delta: 0.1", "position_delta: 0.05"
                )
            )
            new = HeadReplay.load(path)
        self.assertNotEqual(old.config_id, new.config_id)
        self.entered.clear()
        self.release.clear()
        pending = asyncio.create_task(self.requests.request("Look at the red mug.", 3))
        await asyncio.wait_for(self.entered.wait(), 2)
        self.requests.bind_replay(new)
        self.release.set()
        self.assertEqual((await pending)["outcome"], "cancelled")
        self.assertFalse(old.commands)
        self.assertFalse(new.commands)
        report = await self.requests.request("Look at the red mug.", 4)
        self.assertEqual(report["replay_command"]["radians"], 0.05)
        self.assertEqual(self.requests.stop(4), "completed")


if __name__ == "__main__":
    unittest.main()
