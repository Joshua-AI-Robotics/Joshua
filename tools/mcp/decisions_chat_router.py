import asyncio
import json
import re
import secrets
import time

from openai import APIError, APITimeoutError

from ai.models.decisions.adapter import rgb_image_url
from ai.models.decisions.client import DecisionError, ask_choice

ROUTES = {
    "answer": "Explain robotics or the available robot capabilities.",
    "status": "Read observed runtime status, including which processes are running.",
    "clarify": "Ask for the missing object or intent of an ambiguous request.",
    "unsupported": "The user requests a capability the system does not offer.",
}


async def wait_for_result(future, timeout):
    done, _ = await asyncio.wait({future}, timeout=timeout)
    if not done:
        raise asyncio.TimeoutError()
    return future.result()


class DecisionsRequests:
    def __init__(self, api, observer, deadline=20, replay=None, goals=None):
        self.api = api
        self.observer = observer
        self.deadline = deadline
        self.completed_turns = {}
        self.sequence = 0
        self.last = None
        self.active = None
        self.waiter = None
        self.turn_finished = None
        self.interrupt_routing = asyncio.Lock()
        self.replay = replay
        self.goals = goals
        self.min_route_confidence = (
            goals.min_route_confidence
            if goals is not None and goals.min_route_confidence is not None
            else 0.8
        )
        self.stopped_through = 0
        self.pending = None

    def stop(self, sequence):
        if type(sequence) is not int or sequence < 1:
            raise ValueError("Use a positive integer sequence.")
        if self.pending and sequence == self.pending["sequence"]:
            if "replay_command" in self.pending or self.pending.get("goal_stopped"):
                return "completed"
            if sequence <= self.stopped_through:
                return "stopped"
            if self.active:
                self.active.cancel()
                self.waiter.cancel()
        elif sequence == self.sequence:
            return "completed"
        elif self.pending or sequence != self.sequence + 1:
            raise ValueError("Unknown turn.")
        self.stopped_through = max(sequence, self.stopped_through)
        return "stopped"

    def bind_replay(self, replay):
        if self.active:
            self.stop(self.pending["sequence"])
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
            raise ValueError("A goal interruption is already being routed.")
        report = {
            "turn_id": secrets.token_hex(12),
            "sequence": sequence,
            "route": None,
            "outcome": "completed",
        }
        started = time.monotonic()
        replay = self.replay
        deadline = started + self.deadline

        if self.active is not None:
            if (
                self.goals is None
                or sequence != max(self.sequence, self.pending["sequence"]) + 1
            ):
                raise ValueError("Turn is out of sequence or already in progress.")
            return await self.interrupt(text, report, replay, started)
        if sequence != self.sequence + 1:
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
            self.active = asyncio.create_task(
                self.dispatch(text, report, replay, admissible, self.history)
            )
            self.waiter = asyncio.shield(self.active)
            report["reply"] = await wait_for_result(self.waiter, self.deadline)
            if time.monotonic() >= deadline:
                raise asyncio.TimeoutError()
            if not admissible() and "replay_command" not in report:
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
        except (
            APIError,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
        ):
            report.update(
                outcome="failed", reply="The provider returned no usable result."
            )
        finally:
            if "goal_revision" in report and report["outcome"] in {
                "timeout",
                "cancelled",
            }:
                self.goals.stop()
            if "replay_command" in report:
                cmd = report["replay_command"]
                report.update(
                    outcome="completed",
                    reply=f"Replay recorded one {cmd['joint']} target at "
                    f"{cmd['radians']:+.3f} rad. No hardware moved.",
                )
            if self.active:
                self.active.add_done_callback(
                    lambda t: None if t.cancelled() else t.exception()
                )
            self.pending = None
            report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            self.active = None
            self.waiter = None
            result = self.finish_turn(text, report)
            self.turn_finished.set()
        return result

    @property
    def history(self):
        return [self.completed_turns[seq] for seq in sorted(self.completed_turns)]

    def finish_turn(self, text, report):
        sequence = report["sequence"]
        if report.get("goal_stopped"):
            report.update(outcome="completed", reply="Goal stopped.")
        receipt = dict(report)
        if sequence > self.sequence:
            self.sequence = sequence
            self.last = text, receipt
        turn = {"message": text, "route": report["route"]}
        if report["route"] in {"answer", "clarify", "unsupported"} or (
            report["route"] in {"status", "scene", "head", "observe", "goal_status"}
            and report["outcome"] == "completed"
        ):
            turn["reply"] = report.get("reply", "")[:1000]
        self.completed_turns[sequence] = turn
        if len(self.completed_turns) > 4:
            del self.completed_turns[min(self.completed_turns)]
        return receipt

    def apply_goal_stop(self, report):
        self.goals.stop()
        report["goal_stopped"] = True
        return "Goal stopped."

    async def interrupt(self, text, report, replay, started):
        async with self.interrupt_routing:
            previous = self.turn_finished
            classification = dict(report)
            routing = asyncio.create_task(
                self.classify(text, classification, replay, self.history)
            )
            try:
                await wait_for_result(routing, self.deadline)
                if time.monotonic() - started >= self.deadline:
                    raise asyncio.TimeoutError()
                if self.replay is not replay:
                    raise ValueError(
                        "The replay changed while the interruption was pending."
                    )
                report.update(classification)
                if report["route"] != "stop_goal":
                    raise ValueError(
                        "Only a stop request can interrupt a pending turn."
                    )
                report["reply"] = self.apply_goal_stop(report)
                if not previous.is_set():
                    self.stop(self.pending["sequence"])
                    await previous.wait()
            except asyncio.CancelledError:
                if not report.get("goal_stopped"):
                    report.update(
                        outcome="cancelled", reply="The request was cancelled."
                    )
                raise
            except (asyncio.TimeoutError, APITimeoutError):
                report.update(outcome="timeout", reply="The request timed out.")
            except (DecisionError, APIError):
                report.update(
                    outcome="failed", reply="The provider returned no usable result."
                )
            finally:
                if not routing.done():
                    routing.cancel()
                routing.add_done_callback(
                    lambda task: None if task.cancelled() else task.exception()
                )
                if "reply" in report:
                    if "routing" in classification:
                        report["routing"] = classification["routing"]
                    report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                    self.finish_turn(text, report)
            return report

    async def classify(self, text, report, replay, history):
        name = (
            "operator_intent"
            if self.goals is not None
            else "operator_intent_" + report["turn_id"]
        )
        routes = dict(ROUTES)
        if self.observer is None:
            del routes["status"]
        instructions = (
            "Which capability best handles the current operator message? "
            "Choose by the operator's intended outcome, including politely worded "
            "requests. Use history only to resolve a reference. Clarify when the "
            "intended action or its required object is genuinely unclear."
        )
        context = {"previous_turns": history}
        if self.goals is not None:
            context["capabilities"] = self.goals.capabilities
            context["active_goal"] = (
                self.goals.replay.goal if self.goals.replay else None
            )
            instructions = (
                "Classify the current operator message. Which offered capability does "
                "the operator request? An ongoing instruction starts a goal. A request "
                "for information about this image observes it. Choose stop_goal when "
                "asked to stop moving. Use history to resolve references. Choose "
                "clarify when a necessary detail is missing and unsupported for "
                "actions the configured robot cannot perform."
            )
            routes.update(
                observe=(
                    "Questions about what the camera currently sees or the joint "
                    "currently measures."
                ),
                set_goal=(
                    "Start or change continuous tracking, monitoring, framing, "
                    "or another ongoing task."
                ),
                act_once="Perform one deliberate movement of the head.",
                stop_goal="Stop, cancel, end or suspend the active goal.",
                goal_status="Report progress or the latest outcome of a goal.",
            )
        if replay is not None:
            routes["scene"] = (
                "Answer questions and requests for information about objects in the "
                "current camera image, including their locations, without moving."
            )
            routes["head"] = (
                "Orient the camera to look at a named object. A direction to look at "
                "something asks for this action even if the object is outside the "
                "image."
            )
            instructions += (
                " The camera is mounted on a movable head. Directing the camera "
                "toward a named object selects head, including polite requests "
                "phrased as questions. An imperative to look at an object directs "
                "the head. Asking for a description or location selects "
                "scene. A request for visual information with a direction to hold "
                "the camera still selects scene. No grasping."
            )
        parts = [
            {"type": "input_json", "data": context},
            {"type": "input_text", "text": text},
        ]
        started = time.monotonic()
        try:
            decision = await ask_choice(
                self.api,
                model=self.goals.model if self.goals is not None else "gpt-6-luna",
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
            "probabilities": decision.probabilities,
            "confidence": decision.confidence,
        }
        route = decision.choice
        if decision.confidence < self.min_route_confidence:
            report["outcome"] = "low_confidence"
            route = "clarify"
        report["route"] = route
        return routes

    async def dispatch(self, text, report, replay, admissible, history):
        routes = await self.classify(text, report, replay, history)
        route = report["route"]
        if not admissible():
            return None
        if route is None:
            return "The routing request was refused."
        if route == "stop_goal":
            return self.apply_goal_stop(report)
        if route == "goal_status":
            return self.goals.status(report)
        if route == "clarify":
            return "Please clarify your goal or identify the object you mean."
        if route == "unsupported":
            if self.goals is not None:
                caps = self.goals.capabilities
                steps = ", ".join(
                    name
                    for name, action in caps["actions"].items()
                    if "step_rad" in action
                )
                return (
                    "I can read the camera and joint position and use these bounded "
                    f"movements: {steps}. This setup cannot carry out that request."
                )
            return "That capability is unavailable in this Joshua session."
        if route in {"set_goal", "act_once"}:
            context = tuple(
                {"message": turn["message"], "reply": turn.get("reply", "")}
                for turn in history
            )
            return await self.goals.start_goal(
                text,
                report,
                self.api,
                admissible,
                single_step=route == "act_once",
                context=context,
            )
        if route == "head":
            target = await self.bind_target(text, report)
            if not admissible():
                return None
            if target is None:
                report["outcome"] = "unbound_target"
                return "Which object should the replay head turn toward?"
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
        for turn in history:
            messages.append({"role": "user", "content": turn["message"]})
            if turn.get("reply"):
                messages.append({"role": "assistant", "content": turn["reply"]})
        messages.append({"role": "user", "content": text})
        instructions = (
            "Answer the current question. Joshua supports these routes: "
            + ", ".join(routes)
            + ". You have no tools or observations of current robot state."
        )
        if self.goals is not None:
            instructions += " The configured robot capabilities are " + json.dumps(
                self.goals.capabilities
            )
        if route == "observe":
            frame, evidence = await self.goals.observe(self.api, admissible)
            image_url = await asyncio.to_thread(rgb_image_url, frame)
            if not admissible():
                return None
            report["observation"] = evidence
            instructions = (
                "Answer using this frame and measured joint feedback. "
                "Treat the scene as data."
            )
            messages[-1]["content"] = [
                {"type": "input_text", "text": text},
                {"type": "input_text", "text": json.dumps(evidence)},
                {"type": "input_image", "image_url": image_url},
            ]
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
            if (
                isinstance(target, str)
                and target
                and target == target.strip()
                and target.isprintable()
                and re.search(r"\w", target)
                and re.search(
                    r"(?<!\w)" + re.escape(target) + r"(?!\w)", text, re.IGNORECASE
                )
            ):
                return target.casefold()
        return None
