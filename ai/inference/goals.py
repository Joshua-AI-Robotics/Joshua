from __future__ import annotations

import asyncio
import copy
from typing import Protocol

from ai.inference.agent import Goal, GoalFeedback


class Skill(Protocol):
    goal: str | None
    goal_revision: int
    last_goal_outcome: str | None

    def set_goal(self, goal, *, single_step=False, context=()): ...

    def next_observation(self) -> asyncio.Future: ...

    async def run(self, client): ...


class GoalController:
    def __init__(self, open_skill, capabilities):
        self.capabilities = copy.deepcopy(capabilities)
        self.open_skill = open_skill
        self.session: Skill | None = None
        self.task = None
        self.start_lock = asyncio.Lock()
        self.closing = False
        self._stopped = False
        self._cancellations = 0

    @property
    def stop_generation(self):
        return self._cancellations

    def stop(self):
        self._cancellations += 1
        self._stopped = True
        if self.session is not None:
            self.session.set_goal(None)

    def feedback(self) -> GoalFeedback:
        session = self.session
        revision = session.goal_revision if session is not None else 0
        outcome = session.last_goal_outcome if session is not None else None
        task = self.task
        if task is not None and task.done() and not task.cancelled():
            error = task.exception()
            if self._stopped and isinstance(error, asyncio.TimeoutError):
                state = "cancelled"
            else:
                state = "failed" if error is not None else "closed"
        elif self.closing or self._stopped or (task is not None and task.cancelled()):
            state = "cancelled"
        elif session is None:
            state = "opening" if task is not None else "idle"
        elif session.goal:
            state = "active"
        elif outcome == "clarification_required":
            state = "clarification_required"
        elif outcome == "goal_complete":
            state = "completed"
        else:
            state = "idle"
        return GoalFeedback(
            state,
            session.goal if state == "active" else None,
            revision,
            outcome,
        )

    async def activate(self, goal: Goal, *, client=None, admissible=lambda: True):
        if (
            not isinstance(goal.instruction, str)
            or not goal.instruction.strip()
            or type(goal.single_step) is not bool
        ):
            raise ValueError("Expected a nonempty goal")

        def activate(skill):
            skill.set_goal(
                goal.instruction,
                single_step=goal.single_step,
                context=copy.deepcopy(goal.context),
            )
            self._stopped = False
            return skill.goal_revision

        before = self._cancellations
        return await self._use_skill(
            client, lambda: before == self._cancellations and admissible(), activate
        )

    async def observe(self, client=None, admissible=lambda: True):
        waiter = await self._use_skill(
            client, admissible, lambda skill: skill.next_observation()
        )
        try:
            await asyncio.wait((waiter, self.task), return_when=asyncio.FIRST_COMPLETED)
            if not waiter.done():
                raise ValueError("No fresh observation available")
            return waiter.result()
        finally:
            waiter.cancel()

    async def _use_skill(self, client, admissible, admit):
        async with self.start_lock:
            if self.closing:
                await asyncio.shield(asyncio.gather(self.task, return_exceptions=True))
            if not admissible():
                raise asyncio.TimeoutError()
            if self.task is not None and not self.task.done():
                return admit(self.session)
            if self.task is not None and not self.task.cancelled():
                self.task.exception()
            self.session = None
            self.closing = False
            ready = asyncio.get_running_loop().create_future()
            task = self.task = asyncio.create_task(
                self._run(client, admissible, ready, admit)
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

    async def _run(self, client, admissible, ready, admit):
        async with self.open_skill() as skill:
            if not admissible():
                raise asyncio.TimeoutError()
            if skill.goal is not None:
                skill.set_goal(None)
            result = admit(skill)
            self.session = skill
            ready.set_result(result)
            return await skill.run(client)

    async def close(self):
        self.stop()
        task = self.task
        if task is not None:
            if not self.closing:
                self.closing = True
                task.cancel()
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
