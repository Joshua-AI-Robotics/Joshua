import asyncio
import copy

from ai.inference.motor_policy import goal_capabilities
from tools.decisions.pan_command import configured_pan_range


class GoalChat:
    def __init__(self, open_replay, config):
        (model,) = config.ai.models.single_models
        policy = model.decisions_config.policy
        (question,) = policy.questions
        if not question.HasField("operator_goal"):
            raise ValueError("Chat requires an operator goal policy")
        bounds = configured_pan_range(config, question)
        self.capabilities = goal_capabilities(policy, question, bounds)
        settings = model.decisions_config
        self.model = settings.model
        self.min_route_confidence = (
            settings.min_route_confidence
            if settings.HasField("min_route_confidence")
            else None
        )
        self.open_replay = open_replay
        self.replay = None
        self.task = None
        self.start_lock = asyncio.Lock()
        self.closing = False

    def stop(self):
        if self.replay is not None:
            self.replay.set_goal(None)

    def status(self, report):
        if self.task is None:
            return "No active goal."
        if self.closing or self.task.cancelled():
            state = "No active goal."
        elif self.task.done():
            error = self.task.exception()
            if error is not None:
                report["outcome"] = "failed"
                return f"Observation source failed: {error}"
            state = "Observation source closed."
        elif self.replay is None:
            state = "Opening the observation source."
        elif self.replay.goal:
            state = f"Active goal: {self.replay.goal}"
        else:
            state = "No active goal."
        report["last_result"] = next(
            (
                copy.deepcopy(row)
                for row in (reversed(self.replay.rows.values()) if self.replay else ())
                if "outcome" in row
            ),
            None,
        )
        if self.replay and not self.replay.goal:
            if self.replay.last_goal_outcome == "clarification_required":
                return "Please clarify the goal or identify the subject in the image."
            if self.replay.last_goal_outcome == "goal_complete":
                return "Goal completed."
        return state

    async def start_goal(
        self, goal, report, api, admissible, *, single_step=False, context=()
    ):
        def activate(replay):
            replay.set_goal(goal, single_step=single_step, context=context)
            report.update(goal=goal, goal_revision=replay.goal_revision)

        await self._use_replay(api, admissible, activate)
        return f"Accepted goal: {goal}"

    async def observe(self, api, admissible):
        waiter = await self._use_replay(
            api, admissible, lambda replay: replay.next_observation()
        )
        try:
            await asyncio.wait((waiter, self.task), return_when=asyncio.FIRST_COMPLETED)
            if not waiter.done():
                raise ValueError("No fresh camera and joint observation available")
            return waiter.result()
        finally:
            waiter.cancel()

    async def _use_replay(self, api, admissible, admit):
        async with self.start_lock:
            if self.closing:
                await self.close()
            if not admissible():
                raise asyncio.TimeoutError()
            if self.task is not None and not self.task.done():
                return admit(self.replay)
            if self.task is not None and not self.task.cancelled():
                self.task.exception()
            self.replay = None
            self.closing = False
            ready = asyncio.get_running_loop().create_future()
            task = self.task = asyncio.create_task(
                self._play(api, admissible, ready, admit)
            )
            try:
                await asyncio.wait((task, ready), return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                await self.close()
                raise
            if not ready.done():
                task.result()
                raise ValueError("The observation source closed before admission")
            return ready.result()

    async def _play(self, api, admissible, ready, admit):
        async with self.open_replay() as replay:
            if not admissible():
                raise asyncio.TimeoutError()
            if replay.goal is not None:
                replay.set_goal(None)
            result = admit(replay)
            self.replay = replay
            ready.set_result(result)
            return await replay.run(api)

    async def close(self):
        task = self.task
        if task is not None:
            self.stop()
            if not self.closing:
                self.closing = True
                task.cancel()
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
