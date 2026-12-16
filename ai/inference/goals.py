from __future__ import annotations

import asyncio
import copy
from typing import Protocol

from ai.inference.agent import Goal, GoalFeedback


class Skill(Protocol):
    goal: str | None
    goal_revision: int
    last_goal_outcome: str | None

    def set_goal(self, goal, *, single_step=False, context=(), capability=None): ...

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
        self._reset_error = None

    @property
    def stop_generation(self):
        return self._cancellations

    def stop(self):
        self._cancellations += 1
        if self.session is not None and self._reset_error is None:
            try:
                self.session.set_goal(None)
            except BaseException as error:
                self._reset_error = error
                self._cancel_worker()
                raise
        self._stopped = True

    def _cancel_worker(self):
        if self.task is not None and not self.closing:
            self.closing = True
            self.task.cancel()

    @property
    def failure(self):
        if self._reset_error is not None:
            return self._reset_error
        task = self.task
        if task is not None and task.done() and not task.cancelled():
            return task.exception()
        return None

    def feedback(self) -> GoalFeedback:
        session = self.session
        revision = session.goal_revision if session is not None else 0
        outcome = session.last_goal_outcome if session is not None else None
        task = self.task
        error = self.failure
        if error is not None:
            if (
                self._stopped
                and isinstance(error, asyncio.TimeoutError)
                and self._reset_error is None
            ):
                state = "cancelled"
            else:
                state = "failed"
        elif task is not None and task.cancelled():
            state = "cancelled"
        elif outcome == "clarification_required":
            state = "clarification_required"
        elif outcome == "goal_complete":
            state = "completed"
        elif task is not None and task.done():
            state = "closed"
        elif self.closing or self._stopped:
            state = "cancelled"
        elif session is None:
            state = "opening" if task is not None else "idle"
        elif session.goal:
            state = "active"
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
            options = {} if goal.capability is None else {"capability": goal.capability}
            skill.set_goal(
                goal.instruction,
                single_step=goal.single_step,
                context=copy.deepcopy(goal.context),
                **options,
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
            self._reset_error = None
            self.closing = False
            ready = asyncio.get_running_loop().create_future()
            task = self.task = asyncio.create_task(
                self._run(client, admissible, ready, admit)
            )
            try:
                await asyncio.wait((task, ready), return_when=asyncio.FIRST_COMPLETED)
                if self.closing and not task.done():
                    await asyncio.shield(task)
            except asyncio.CancelledError:
                await self.close()
                raise
            if task.done():
                task.result()
            if not ready.done():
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
            try:
                return await skill.run(client)
            finally:
                self.closing = True

    async def close(self):
        try:
            self.stop()
        finally:
            self._cancel_worker()
            if self.task is not None:
                await asyncio.shield(asyncio.gather(self.task, return_exceptions=True))
