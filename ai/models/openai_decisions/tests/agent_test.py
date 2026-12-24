import unittest
from dataclasses import asdict
from unittest.mock import Mock, patch

from ai.inference.agent import AgentError, AgentRequest, GoalFeedback, select_capability
from ai.models.openai_decisions.agent import OpenAIDecisionsAgent
from ai.models.openai_decisions.client import Decision


class OpenAIDecisionsAgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = Mock()
        self.agent = OpenAIDecisionsAgent(self.api, "gpt-6-luna")

    async def test_feedback_is_independent_of_capabilities(self):
        feedback = GoalFeedback("active", "Track the cup", revision=7)
        routes = {"status": "Report progress", "stop": "Stop tracking"}
        answer = Decision("status", 1.0, None, {}, {"status": 1.0, "stop": 0.0})
        with patch(
            "ai.models.openai_decisions.agent.ask_choice", return_value=answer
        ) as ask:
            for capabilities in (None, {}):
                with self.subTest(capabilities=capabilities):
                    request = AgentRequest(
                        "turn",
                        "How is it going?",
                        routes,
                        capabilities=capabilities,
                        feedback=feedback,
                    )
                    await select_capability(self.agent, request)
                    context = ask.await_args.kwargs["content"][0]["data"]
                    self.assertEqual(context["active_goal"], feedback.goal)
                    self.assertEqual(context["progress"], asdict(feedback))
                    self.assertEqual(
                        "capabilities" in context, capabilities is not None
                    )

    async def test_invalid_routes_fail_before_calling_provider(self):
        for count in (0, 1, 256):
            with self.subTest(count=count):
                routes = {str(i): "Route" for i in range(count)}
                request = AgentRequest("turn", "Status", routes)
                with self.assertRaises(AgentError) as error:
                    await select_capability(self.agent, request)
                self.assertEqual(error.exception.reason, "invalid_inputs")
        self.api.decisions.with_raw_response.create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
