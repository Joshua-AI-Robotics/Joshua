import asyncio
import base64
import copy
import io
import json
import unittest
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

import httpx2
from mcp.shared.memory import create_connected_server_and_client_session
from openai import AsyncOpenAI
from PIL import Image

from ai.inference.manifest import repo_root
from tools.decisions.head_replay import TrackingReplay, load_tracking_config
from tools.mcp.decisions_request import DecisionsRequests
from tools.mcp.decisions_server import make_server
from tools.mcp.head_replay import HeadReplay
from tools.mcp.snapshot_observer import SnapshotObserver
from tools.mcp.tracking_chat import TrackingChat


class DecisionsRequestTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.route = "answer"
        self.confidence = 0.97
        self.motor_confidence = 0.97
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
            root / "config/config_preset/example/decisions_tracking_replay.pbtxt"
        )
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = 3000
        settings.max_receipt_age_ms = 3500
        trace = json.loads((root / "tools/decisions/head_trace.json").read_text())
        position, frame, _, reply = trace["events"][:4]
        trace.pop("target")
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

        async def handle(request):
            body = json.loads(request.content)
            texts = [
                s["text"]
                for s in body["input"][0]["content"]
                if s["type"] == "input_text"
            ]
            target = texts[texts.index("target") + 1]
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
            tracking = TrackingChat(lambda: nullcontext(TrackingReplay(config, trace)))
            requests = DecisionsRequests(api, self.observer, tracking=tracking)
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

                    self.assertEqual(
                        (await turn(1, "Track the red mug"))["target"], "red mug"
                    )
                    self.assertEqual(
                        await asyncio.wait_for(entered.get(), 2), "red mug"
                    )
                    self.assertEqual(
                        (await turn(2, "Track the blue bottle"))["target"],
                        "blue bottle",
                    )
                    self.assertEqual(
                        (await turn(2, "Track the blue bottle"))["goal_revision"], 2
                    )
                    self.assertEqual(
                        await asyncio.wait_for(entered.get(), 2), "blue bottle"
                    )
                    self.assertEqual(
                        await asyncio.wait_for(entered.get(), 2), "blue bottle"
                    )
                    self.assertEqual(
                        (await turn(3, "Track the red mug but keep the head still"))[
                            "route"
                        ],
                        "stop_tracking",
                    )
                    rows = await asyncio.wait_for(tracking.task, 3)
                    status = await turn(4, "Tracking status")
                    self.assertEqual(status["reply"], "Playback finished.")
                    self.assertEqual(status["last_result"]["outcome"], "inactive")
            finally:
                await tracking.close()

        self.assertEqual(received, ["red mug", "blue bottle", "blue bottle"])
        self.assertEqual(
            [row["outcome"] for row in rows],
            ["inactive", "command", "inactive", "inactive"],
        )
        self.assertEqual([row["goal_revision"] for row in rows], [1, 2, 2, 3])
        self.assertEqual(
            [row["target"] for row in rows],
            ["red mug", "blue bottle", "blue bottle", None],
        )
        self.assertEqual(
            [row["command_rad"] is not None for row in rows],
            [False, True, False, False],
        )

    async def test_named_object_localization_uses_verified_crop_and_survives_stop(self):
        root = repo_root()
        config = load_tracking_config(
            root / "config/config_preset/example/decisions_detected_object_replay.pbtxt"
        )
        settings = config.ai.models.single_models[0].decisions_config
        settings.deadline_ms = settings.max_receipt_age_ms = 10000
        trace = json.loads((root / "tools/decisions/head_trace.json").read_text())
        trace.pop("target")
        trace["events"] = trace["events"][:2]
        frame = trace["events"][1]["packet"]["image"]
        canvas = Image.new("RGB", (600, 200), "gray")
        entered = asyncio.Event()
        hold_answer = False
        targets = []
        selected = None

        async def verify(request):
            nonlocal selected
            body = json.loads(request.content)
            (question,) = body["questions"]
            parts = body["input"][0]["content"]
            target = next(
                parts[i + 1]["text"]
                for i, part in enumerate(parts)
                if part.get("text") == "target"
            )
            targets.append(target)
            labels = [entry["value"] for entry in question["choices"]]
            selected = "target_absent"
            if target == "red mug":
                for i, part in enumerate(parts):
                    if part.get("text", "").startswith("region_"):
                        png = base64.b64decode(parts[i + 1]["image_url"].split(",")[1])
                        with Image.open(io.BytesIO(png)) as crop:
                            if 115 < crop.width < 140 and 130 < crop.height < 160:
                                selected = part["text"]
                self.assertTrue(selected.startswith("region_"))
            if hold_answer:
                entered.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    pass
            answer = {
                "name": question["name"],
                "type": "choice",
                "choice": selected,
                "confidence": 1.0,
                "probabilities": [
                    {"value": name, "probability": float(name == selected)}
                    for name in labels
                ],
            }
            return httpx2.Response(
                200, json={"model": settings.model, "answers": [answer]}
            )

        async with AsyncOpenAI(
            api_key="test",
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(verify)),
        ) as api:
            tracking = TrackingChat(lambda: nullcontext(TrackingReplay(config, trace)))
            self.addAsyncCleanup(tracking.close)
            chat = DecisionsRequests(api, self.observer, tracking=tracking)
            with Image.open(root / "tools/decisions/testdata/coffee.jpg") as photo:
                for sequence, offset in enumerate((0, 150, 300), 1):
                    canvas.paste("gray", (0, 0, *canvas.size))
                    canvas.paste(photo, (offset, 0))
                    frame.update(
                        width=canvas.width,
                        height=canvas.height,
                        data=base64.b64encode(canvas.tobytes()).decode(),
                    )
                    self.assertEqual(
                        (await chat.request("Track the red mug", sequence))["target"],
                        "red mug",
                    )
                    (row,) = await asyncio.wait_for(tracking.task, 15)
                    decision = row["decision"]
                    self.assertEqual(
                        decision["choice"],
                        ("target_left", "target_centered", "target_right")[
                            sequence - 1
                        ],
                    )
                    self.assertEqual(decision["selected_option"], selected)
                    left, top, right, bottom = decision["localization"]["boxes"][
                        selected
                    ]
                    self.assertTrue(left <= offset + 144 < right and top <= 65 < bottom)
                    if sequence == 2:
                        self.assertIsNone(row["command_rad"])
                    else:
                        self.assertAlmostEqual(
                            row["command_rad"], 0.1 if sequence == 1 else 0.3
                        )
            await chat.request("Track the blue mug", 4)
            (row,) = await asyncio.wait_for(tracking.task, 15)
            self.assertEqual(
                row["decision"]["localization"]["status"], "color_mismatch"
            )
            self.assertIsNone(row["command_rad"])
            hold_answer = True
            await chat.request("Track the red mug", 5)
            await asyncio.wait_for(entered.wait(), 10)
            self.assertEqual(
                (await chat.request("Stop tracking", 6))["route"], "stop_tracking"
            )
            (row,) = await asyncio.wait_for(tracking.task, 15)
            self.assertEqual(row["outcome"], "inactive")
            self.assertIsNone(row["command_rad"])
            frame["data"] = base64.b64encode(
                bytes(canvas.width * canvas.height * 3)
            ).decode()
            await chat.request("Track the red mug", 7)
            (row,) = await asyncio.wait_for(tracking.task, 15)
            self.assertEqual(row["decision"]["localization"]["status"], "no_candidates")
            self.assertIsNone(row["command_rad"])
            hold_answer = False
            with Image.open(root / "tools/decisions/testdata/coffee.jpg") as photo:
                canvas.paste(photo, (0, 0))
            frame["data"] = base64.b64encode(canvas.tobytes()).decode()
            await chat.request("Track the red mug", 8)
            (row,) = await asyncio.wait_for(tracking.task, 15)
            self.assertEqual(
                row["decision"]["localization"]["status"], "ambiguous_candidates"
            )
            self.assertIsNone(row["command_rad"])
            await chat.request("Track the striped vessel", 9)
            (row,) = await asyncio.wait_for(tracking.task, 15)
            self.assertEqual(row["decision"]["choice"], "target_absent")
            self.assertIsNone(row["command_rad"])
        self.assertEqual(targets, ["red mug"] * 4 + ["striped vessel"])

    async def test_stop_preempts_an_unrelated_busy_turn(self):
        replay = Mock(goal_revision=1)

        async def play(api):
            await asyncio.Future()

        replay.run = play
        tracking = TrackingChat(lambda: nullcontext(replay))
        self.addAsyncCleanup(tracking.close)
        requests = DecisionsRequests(self.api, self.observer, tracking=tracking)
        self.delay = True
        async with create_connected_server_and_client_session(
            make_server(requests)
        ) as client:
            await client.call_tool(
                "request_decision", {"sequence": 1, "text": "Track the red mug"}
            )
            replay.set_target.assert_called_with("red mug")
            pending = asyncio.create_task(
                client.call_tool(
                    "request_decision", {"sequence": 2, "text": "What is a servo?"}
                )
            )
            await asyncio.wait_for(self.entered.wait(), 2)
            args = {"sequence": 3, "text": "Please stop tracking!"}
            result = await asyncio.wait_for(
                client.call_tool("request_decision", args), 2
            )
            self.assertEqual(result.structuredContent["route"], "stop_tracking")
            self.assertEqual((await pending).structuredContent["outcome"], "cancelled")
            tracking.replay.set_target.assert_called_with(None)
            retry = await client.call_tool("request_decision", args)
            self.assertEqual(result.structuredContent, retry.structuredContent)
        self.assertEqual(self.calls, ["decisions"])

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

        tracking = TrackingChat(open_replay)
        requests = DecisionsRequests(
            self.api, self.observer, deadline=0.05, tracking=tracking
        )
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

        tracking = TrackingChat(open_replay)
        self.addAsyncCleanup(tracking.close)
        requests = DecisionsRequests(self.api, self.observer, tracking=tracking)
        start = asyncio.create_task(requests.request("Track the mug", 1))
        await asyncio.wait_for(opening.wait(), 2)
        veto = await asyncio.wait_for(
            requests.request("Could you please keep the camera still?", 2), 2
        )
        self.assertEqual(veto["route"], "stop_tracking")
        self.assertEqual((await start)["outcome"], "cancelled")
        self.assertEqual(
            await requests.request("Could you please keep the camera still?", 2), veto
        )
        status = await requests.request("Tracking status", 3)
        self.assertEqual(
            (status["outcome"], status["reply"]), ("completed", "Tracking stopped.")
        )
        self.assertEqual((await requests.request("Track the", 4))["route"], "clarify")
        self.assertIsNone(tracking.replay)
        self.assertEqual(self.calls, [])

    async def test_cancelling_a_just_activated_goal_clears_it(self):
        replay = Mock(goal_revision=1, run=AsyncMock())
        tracking = TrackingChat(lambda: nullcontext(replay))
        self.addAsyncCleanup(tracking.close)
        requests = DecisionsRequests(self.api, self.observer, tracking=tracking)

        def set_target(target):
            if target is not None:
                requests.stop(1)

        replay.set_target.side_effect = set_target
        result = await requests.request("Track a mug", 1)
        self.assertEqual(result["outcome"], "cancelled")
        replay.set_target.assert_called_with(None)

    async def test_status_retry_keeps_original_feedback(self):
        tracking = TrackingChat(None)
        row = {"outcome": "command", "next_measured_feedback": None}
        tracking.replay = Mock(rows={1: row})
        tracking.task = asyncio.get_running_loop().create_future()
        self.addCleanup(tracking.task.cancel)
        requests = DecisionsRequests(self.api, self.observer, tracking=tracking)
        first = await requests.request("Tracking status", 1)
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
            for seq, (text, route, position) in enumerate(
                [
                    ("Look at the red mug.", "head", 0.1),
                    ("Tell me where the mug is, don't move.", "scene", None),
                    ("Point your head at the blue mug.", "head", -0.1),
                    ("Look at the green bottle.", "head", None),
                    ("Can you look left?", "clarify", None),
                    ("Lift the mug.", "unsupported", None),
                ],
                1,
            ):
                self.route = route
                self.calls.clear()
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
                    + {"scene": ["responses"], "head": ["motor"]}.get(route, []),
                )
                self.calls.clear()
                repeat = await client.call_tool("request_decision", args)
                self.assertEqual(repeat.structuredContent, result)
                self.assertEqual(self.calls, [])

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
            self.assertEqual(report["outcome"], "failed")
            self.assertNotIn("head", self.labels)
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
        self.motor_confidence = 0.77
        report = await self.requests.request("Look at the green bottle.", 8)
        self.assertEqual(report["outcome"], "low_confidence")
        self.assertIn("uncertain", report["reply"])
        self.assertNotIn("missing", report["reply"])
        self.assertFalse(empty.commands)

    async def test_keep_head_still_withholds_motion_before_routing(self):
        replay = HeadReplay.load()
        self.requests.bind_replay(replay)
        self.binding = "red mug"
        text = "Keep the head still and tell me where the red mug is."
        self.route = "head"
        rejected = await self.requests.request(text, 1)
        self.assertNotIn("head", self.labels)
        self.assertEqual(rejected["outcome"], "failed")
        self.assertEqual(self.calls, ["decisions"])
        self.assertFalse(replay.commands)

        self.calls.clear()
        self.route = "scene"
        visual = await self.requests.request(text, 2)
        self.assertIn("red mug", visual["reply"])
        self.assertEqual(self.calls, ["decisions", "responses"])
        self.assertFalse(replay.commands)

        self.route = "head"
        motion = await self.requests.request(
            "Please still point your head at the red mug.", 3
        )
        self.assertEqual(motion["replay_command"], {"joint": "pan", "radians": 0.1})
        self.assertEqual(len(replay.commands), 1)

    async def test_stop_and_rebind_reject_late_motor_results(self):
        old = HeadReplay.load()
        self.requests.bind_replay(old)
        self.route, self.hold_motor = "head", True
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
