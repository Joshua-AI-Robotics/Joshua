import asyncio
import json
import re
import secrets
import time
from collections import deque

from openai import APIError, APITimeoutError

from ai.models.decisions.client import DecisionError, ask_choice

ROUTES = {
    "answer": "Explain a concept or answer a general question about robotics.",
    "status": "Read observed runtime status, including which processes are running.",
    "clarify": "Ask for the missing object or intent of an ambiguous request.",
    "unsupported": "The user requests a capability the system does not offer.",
}


class DecisionsRequests:
    def __init__(self, api, observer, deadline=20, replay=None, tracking=None):
        self.api = api
        self.observer = observer
        self.deadline = deadline
        self.history = deque(maxlen=4)
        self.sequence = 0
        self.last = None
        self.active = None
        self.waiter = None
        self.turn_finished = None
        self.interrupt_routing = asyncio.Lock()
        self.replay = replay
        self.tracking = tracking
        self.stopped_through = 0
        self.pending = None

    def stop(self, sequence):
        if type(sequence) is not int or sequence < 1:
            raise ValueError("Use a positive integer sequence.")
        if sequence == self.sequence:
            return "completed"
        if sequence != self.sequence + 1:
            raise ValueError("Unknown turn.")
        if self.pending and "replay_command" in self.pending:
            return "completed"
        self.stopped_through = sequence
        if self.active:
            self.active.cancel()
            self.waiter.cancel()
        return "stopped"

    def bind_replay(self, replay):
        if self.active:
            self.stop(self.sequence + 1)
        self.replay = replay

    async def request(self, text, sequence):
        if type(text) is not str or not 0 < len(text.strip()) <= 2000:
            raise ValueError("Enter between 1 and 2000 characters.")
        if type(sequence) is not int or sequence < 1:
            raise ValueError("Use a positive integer turn sequence.")
        text = text.strip()
        if sequence == self.sequence and self.last and self.last[0] == text:
            return self.last[1]
        if self.interrupt_routing.locked():
            raise ValueError("A tracking interruption is already being routed.")
        report = {
            "turn_id": secrets.token_hex(12),
            "sequence": sequence,
            "route": None,
            "outcome": "completed",
        }
        started = time.monotonic()
        replay = self.replay
        deadline = started + self.deadline

        interrupt = self.active is not None
        if interrupt:
            if self.tracking is None or sequence != self.sequence + 2:
                raise ValueError("Turn is out of sequence or already in progress.")
            async with self.interrupt_routing:
                previous = self.turn_finished
                routing = asyncio.create_task(self.classify(text, report, replay))
                try:
                    await asyncio.wait_for(asyncio.shield(routing), self.deadline)
                finally:
                    if not routing.done():
                        routing.cancel()
                        routing.add_done_callback(
                            lambda task: None if task.cancelled() else task.exception()
                        )
                if time.monotonic() >= deadline or self.replay is not replay:
                    raise ValueError(
                        "The interruption expired before it could be applied."
                    )
                if report["route"] != "stop_tracking":
                    raise ValueError(
                        "Only a stop request can interrupt a pending turn."
                    )
                self.tracking.stop()
                if not previous.is_set():
                    self.stop(sequence - 1)
                    await previous.wait()
        if sequence != self.sequence + 1 or self.active:
            raise ValueError("Turn is out of sequence or already in progress.")

        def admissible():
            return (
                self.pending is report
                and self.replay is replay
                and sequence > self.stopped_through
                and time.monotonic() < deadline
            )

        self.pending = report
        self.turn_finished = asyncio.Event()
        try:
            if sequence <= self.stopped_through:
                raise asyncio.CancelledError()
            if interrupt:
                report["reply"] = "Tracking stopped."
            else:
                self.active = asyncio.create_task(
                    self.dispatch(text, report, replay, admissible)
                )
                self.waiter = asyncio.shield(self.active)
                report["reply"] = await asyncio.wait_for(self.waiter, self.deadline)
            if not interrupt and not admissible() and "replay_command" not in report:
                raise asyncio.CancelledError()
        except (asyncio.TimeoutError, APITimeoutError):
            self.stop(sequence)
            report.update(outcome="timeout", reply="The request timed out.")
        except asyncio.CancelledError:
            stopped = sequence <= self.stopped_through
            self.stop(sequence)
            report.update(outcome="cancelled", reply="The request was cancelled.")
            if not stopped:
                raise
        except (APIError, ValueError, TypeError, KeyError, AttributeError):
            report.update(
                outcome="failed", reply="The provider returned no usable result."
            )
        finally:
            if "goal_revision" in report and report["outcome"] in {
                "timeout",
                "cancelled",
            }:
                self.tracking.stop()
            if "replay_command" in report:
                cmd = report["replay_command"]
                report.update(
                    outcome="completed",
                    reply=f"Replay recorded one {cmd['joint']} target at "
                    f"{cmd['radians']:+.3f} rad. No hardware moved.",
                )
            if self.active and not self.active.done():
                self.active.add_done_callback(
                    lambda t: None if t.cancelled() else t.exception()
                )
            self.pending = None
            report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            self.active = None
            self.waiter = None
            self.turn_finished.set()
            self.sequence = sequence
            self.last = text, dict(report)
            turn = {"message": text, "route": report["route"]}
            if report["route"] in {"answer", "clarify", "unsupported"} or (
                report["route"] == "status" and report["outcome"] == "completed"
            ):
                turn["reply"] = report.get("reply", "")[:1000]
            self.history.append(turn)
        return self.last[1]

    async def classify(self, text, report, replay):
        name = "operator_intent_" + report["turn_id"]
        routes = dict(ROUTES)
        instructions = (
            "Which capability best handles the current operator message? "
            "Choose by the operator's intended outcome, including politely worded "
            "requests. Use history only to resolve a reference. Clarify when the "
            "intended action or its required object is genuinely unclear."
        )
        context = {"previous_turns": list(self.history)}
        if self.tracking is not None:
            instructions += (
                " This camera follows objects in a recording. A request to follow "
                "a named object selects track, even when a different object was "
                "previously tracked. A question about current tracking selects "
                "tracking_status. A request to end tracking selects stop_tracking. "
                "Use answer for questions about how to operate tracking."
            )
            routes["stop_tracking"] = (
                "The operator wants tracking or camera motion to cease, pause, or "
                "stay still. Includes a short stop directive during tracking. "
                "A request to remain still takes precedence over a new target. "
                "Exclude questions about stopping and requests to continue."
            )
            routes["track"] = (
                "Follow a named object with the camera. Start, resume, or switch "
                "the tracking goal."
            )
            routes["tracking_status"] = (
                "Report the current tracking goal, whether tracking is active, "
                "or the latest tracking result from playback."
            )
            context["tracking_target"] = (
                self.tracking.replay.target if self.tracking.replay else None
            )
        if replay is not None:
            routes["scene"] = (
                "Answer questions and requests for information about objects in the "
                "current camera image, including their locations, without moving."
            )
            routes["head"] = (
                "Turn the camera toward one named object on the operator's request."
            )
            instructions += (
                " The camera is mounted on a movable head. Directing the camera "
                "toward a named object selects head, including polite requests "
                "phrased as questions. Asking about what the image shows selects "
                "scene. Honor instructions to stay still. No grasping."
            )
        parts = [
            {"type": "input_json", "data": context},
            {"type": "input_text", "text": text},
        ]
        started = time.monotonic()
        try:
            decision = await ask_choice(
                self.api,
                model="gpt-6-luna",
                name=name,
                instructions=instructions,
                choices=routes,
                content=parts,
            )
        except DecisionError as exc:
            report["routing"] = {
                "ms": round((time.monotonic() - started) * 1000),
                "request_id": exc.request_id,
                "tokens": exc.tokens.get("total_tokens"),
            }
            if exc.reason == "expired":
                raise asyncio.TimeoutError() from exc
            if exc.reason == "refused":
                report["outcome"] = "refused"
                return routes
            raise
        report["routing"] = {
            "ms": round((time.monotonic() - started) * 1000),
            "request_id": decision.request_id,
            "tokens": decision.tokens.get("total_tokens"),
            "candidate": decision.choice,
            "confidence": decision.confidence,
        }
        route = decision.choice
        if decision.confidence < 0.8:
            report["outcome"] = "low_confidence"
            route = "clarify"
        report["route"] = route
        return routes

    async def dispatch(self, text, report, replay, admissible):
        routes = await self.classify(text, report, replay)
        route = report["route"]
        if not admissible():
            raise asyncio.CancelledError()
        if route is None:
            return "The routing request was refused."
        if route == "stop_tracking":
            self.tracking.stop()
            return "Tracking stopped."
        if route == "tracking_status":
            return self.tracking.status(report)
        if route == "clarify":
            return "What would you like Joshua to do, and which target do you mean?"
        if route == "unsupported":
            return "That capability is unavailable in this Joshua session."
        if route in {"head", "track"}:
            target = await self.bind_target(text, report)
            if not admissible():
                raise asyncio.CancelledError()
            if target is None:
                report["outcome"] = "unbound_target"
                if route == "track":
                    report["route"] = "clarify"
                    return "Which object should I track?"
                return "Which object should the replay head turn toward?"
            if route == "track":
                return await self.tracking.track(target, report, self.api, admissible)
            report["config_id"] = replay.config_id
            return await replay.step(target, report, self.api, admissible)
        if route == "status":
            observed = await self.observer.get_runtime_status()
            report["observation"] = {
                k: observed[k]
                for k in (
                    "availability",
                    "instance_id",
                    "snapshot_sequence",
                    "snapshot_age_seconds",
                    "status_code",
                )
            }
            if observed["availability"] != "fresh":
                report["outcome"] = observed["availability"]
                return "Current runtime status is unavailable. " + observed["message"]
            data = observed["data"]
            names = [p["node_name"] for p in data["processes"][:20]]
            processes = ", ".join(names) if names else "none"
            if data["tracked_process_count"] > len(names):
                processes += f" (first {len(names)} of {data['tracked_process_count']})"
            return (
                f"Runtime phase: {data['phase']}. "
                f"Observed processes: {processes}. "
                f"Snapshot age: {observed['snapshot_age_seconds']:.2f} s."
            )
        started = time.monotonic()
        messages = []
        for turn in self.history:
            messages.append({"role": "user", "content": turn["message"]})
            if turn.get("reply"):
                messages.append({"role": "assistant", "content": turn["reply"]})
        messages.append({"role": "user", "content": text})
        instructions = (
            "Answer the current question. Joshua supports these routes: "
            + ", ".join(routes)
            + ". You have no tools or observations of current robot state."
        )
        if route == "scene":
            instructions += (
                " Answer only the specific visual question using the synthetic replay "
                "frame. Omit incidental details and speculation."
            )
            messages[-1]["content"] = [
                {"type": "input_text", "text": text},
                {"type": "input_image", "image_url": replay.image_url},
            ]
        response = await self.api.responses.create(
            model="gpt-4.1-mini-2025-04-14",
            instructions=instructions,
            input=messages,
            store=False,
            max_output_tokens=384,
        )
        report["answer"] = {
            "ms": round((time.monotonic() - started) * 1000),
            "request_id": response._request_id,
            "tokens": getattr(response.usage, "total_tokens", None),
        }
        if response.status != "completed" or not response.output_text.strip():
            report["outcome"] = "unanswered"
            return "The answer provider could not complete this reply."
        reply = response.output_text.strip()
        return "Synthetic camera replay\n\n" + reply if route == "scene" else reply

    async def bind_target(self, text, report):
        started = time.monotonic()
        binding = await self.api.responses.create(
            model="gpt-4.1-mini-2025-04-14",
            store=False,
            max_output_tokens=96,
            instructions=(
                "Copy the named object's description verbatim from this operator "
                "message, omitting the article. A polite request phrased as a "
                "question can direct the camera to face or follow an object. "
                "Extract the object when the operator wants that action performed. "
                "Return null for an inquiry about capabilities or the scene, "
                "a prohibition, a conditional action, multiple targets, a direction "
                "alone, or an unresolved reference."
            ),
            input=text,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "visual_target",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["target"],
                        "properties": {"target": {"type": ["string", "null"]}},
                    },
                }
            },
        )
        report["binding_ms"] = round((time.monotonic() - started) * 1000)
        report["binding_id"] = binding._request_id
        report["binding_tokens"] = getattr(binding.usage, "total_tokens", None)
        if binding.status == "completed" and binding.output_text:
            bound = json.loads(binding.output_text)
            target = bound.get("target") if isinstance(bound, dict) else None
            if isinstance(target, str) and re.fullmatch(
                r"[\w]+(?:[ -][\w]+){0,5}", target
            ):
                if re.search(
                    r"(?<!\w)" + re.escape(target) + r"(?!\w)", text, re.IGNORECASE
                ):
                    return target.casefold()
        return None
