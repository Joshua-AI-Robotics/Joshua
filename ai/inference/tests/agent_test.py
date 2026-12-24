import asyncio
import unittest
from contextlib import asynccontextmanager, nullcontext
from unittest.mock import AsyncMock

from ai.inference.agent import (
    AgentDecision,
    AgentRequest,
    Goal,
    InvalidDecision,
    select_capability,
)
from ai.inference.goals import GoalController


class LocalSkill:
    goal = None
    goal_revision = 0
    last_goal_outcome = None

    def set_goal(self, goal, **kwargs):
        self.goal = goal
        self.goal_revision += 1
        self.last_goal_outcome = None

    def next_observation(self):
        frame = asyncio.get_running_loop().create_future()
        frame.set_result("frame")
        return frame

    async def run(self, client):
        await asyncio.Future()


class AgentTest(unittest.IsolatedAsyncioTestCase):
    async def test_agent_selects_skill_from_feedback_without_chat(self):
        skill = LocalSkill()
        goals = GoalController(lambda: nullcontext(skill), {"joint": "lift"})
        self.addAsyncCleanup(goals.close)

        class Planner:
            async def decide(self, request):
                self.asserted_joint = request.capabilities["joint"]
                if request.feedback.state == "completed":
                    return AgentDecision("stop_goal", 1)
                return AgentDecision("set_goal", 1, instruction="Raise the lift")

        planner = Planner()

        def request():
            return AgentRequest(
                "one",
                "Get ready",
                {"set_goal": "Move", "stop_goal": "Stop"},
                capabilities=goals.capabilities,
                feedback=goals.feedback(),
            )

        plan = await select_capability(planner, request())
        self.assertEqual(planner.asserted_joint, "lift")
        revision = await goals.activate(Goal(plan.instruction))
        self.assertEqual(goals.feedback().state, "active")
        self.assertEqual(goals.feedback().revision, revision)
        self.assertEqual(skill.goal, "Raise the lift")
        skill.set_goal(None)
        skill.last_goal_outcome = "single_step_finished"
        self.assertEqual(goals.feedback().state, "idle")
        self.assertEqual(goals.feedback().outcome, "single_step_finished")
        skill.last_goal_outcome = "goal_complete"
        self.assertEqual(
            (await select_capability(planner, request())).route, "stop_goal"
        )
        goals.stop()
        self.assertEqual(goals.feedback().state, "cancelled")

    async def test_stop_during_open_prevents_late_activation(self):
        skill = LocalSkill()
        entered, release = asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def open_skill():
            entered.set()
            await release.wait()
            yield skill

        goals = GoalController(open_skill, {})
        self.addAsyncCleanup(goals.close)
        task = asyncio.create_task(goals.activate(Goal("Move")))
        await asyncio.wait_for(entered.wait(), 1)
        goals.stop()
        release.set()
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(task, 1)
        self.assertIsNone(skill.goal)
        self.assertEqual(goals.feedback().state, "cancelled")

    async def test_close_rejects_queued_observation_but_allows_a_new_one(self):
        entered, release = asyncio.Event(), asyncio.Event()
        opened = []

        @asynccontextmanager
        async def open_skill():
            skill = LocalSkill()
            opened.append(skill)
            entered.set()
            await release.wait()
            yield skill

        goals = GoalController(open_skill, {})
        self.addAsyncCleanup(goals.close)
        activation = asyncio.create_task(goals.activate(Goal("Move")))
        await asyncio.wait_for(entered.wait(), 1)
        observation = asyncio.create_task(goals.observe())
        await asyncio.sleep(0)
        await goals.close()
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await activation
        with self.assertRaises(asyncio.TimeoutError):
            await observation
        self.assertEqual(len(opened), 1)
        self.assertTrue(goals.task.done())
        self.assertEqual(await asyncio.wait_for(goals.observe(), 1), "frame")
        self.assertEqual(len(opened), 2)

    async def test_close_preserves_worker_timeout(self):
        skill = LocalSkill()
        fail = asyncio.Event()
        timeout = asyncio.TimeoutError("skill timed out")

        async def run(client):
            await fail.wait()
            raise timeout

        skill.run = run
        goals = GoalController(lambda: nullcontext(skill), {})
        await goals.activate(Goal("Move"))
        fail.set()
        with self.assertRaises(asyncio.TimeoutError):
            await goals.task
        self.assertEqual(goals.feedback().state, "failed")
        await goals.close()
        self.assertEqual(goals.feedback().state, "failed")
        self.assertIs(goals.failure, timeout)

    async def test_startup_error_is_not_acknowledged_as_a_goal(self):
        skill = LocalSkill()
        skill.run = AsyncMock(side_effect=ValueError("startup failed"))
        goals = GoalController(lambda: nullcontext(skill), {})
        with self.assertRaisesRegex(ValueError, "startup failed"):
            await goals.activate(Goal("Move"))
        self.assertEqual(goals.feedback().state, "failed")
        self.assertTrue(goals.task.done())

    async def test_admission_waits_for_exiting_skill_and_reopens(self):
        finish = asyncio.Event()
        exiting = asyncio.Event()
        release = asyncio.Event()
        first, second = LocalSkill(), LocalSkill()

        async def run(client):
            await finish.wait()

        first.run = run
        skills = iter((first, second))

        @asynccontextmanager
        async def opening():
            skill = next(skills)
            yield skill
            if skill is first:
                exiting.set()
                await release.wait()

        goals = GoalController(opening, {})
        self.addAsyncCleanup(goals.close)
        await goals.activate(Goal("First"))
        finish.set()
        await asyncio.wait_for(exiting.wait(), 1)
        attempt = asyncio.create_task(goals.activate(Goal("Second")))
        await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(attempt, 1)
        self.assertEqual(first.goal, "First")
        self.assertEqual(second.goal, "Second")
        self.assertIs(goals.session, second)

    async def test_reset_error_releases_skill_and_reports_failure(self):
        skill = LocalSkill()
        released = asyncio.Event()

        @asynccontextmanager
        async def opening():
            try:
                yield skill
            finally:
                released.set()

        goals = GoalController(opening, {})
        await goals.activate(Goal("Move"))

        def fail_reset(goal):
            raise RuntimeError("reset failed")

        skill.set_goal = fail_reset
        with self.assertRaisesRegex(RuntimeError, "reset failed"):
            await goals.close()
        self.assertTrue(released.is_set())
        self.assertTrue(goals.task.done())
        self.assertEqual(goals.feedback().state, "failed")
        self.assertEqual(str(goals.failure), "reset failed")

    async def test_unoffered_route_invalid_confidence_and_goal_are_rejected(self):
        request = AgentRequest("one", "Observe", {"observe": "Show state"})
        for decision in (
            AgentDecision("move", 1),
            AgentDecision("observe", float("nan")),
            AgentDecision("observe", 1, instruction="Move"),
        ):
            agent = AsyncMock()
            agent.decide.return_value = decision
            with self.assertRaises(InvalidDecision):
                await select_capability(agent, request)

        async def tamper(snapshot):
            snapshot.routes["move"] = "Move"
            return AgentDecision("move", 1)

        agent.decide.side_effect = tamper
        with self.assertRaises(InvalidDecision):
            await select_capability(agent, request)
        self.assertNotIn("move", request.routes)


if __name__ == "__main__":
    unittest.main()
