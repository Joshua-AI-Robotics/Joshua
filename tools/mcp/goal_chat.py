import copy

from ai.inference.agent import Goal
from ai.inference.goals import GoalController
from ai.inference.motor_policy import goal_capabilities
from tools.decisions.pan_command import configured_pan_range


class GoalChat(GoalController):
    def __init__(self, open_tracking, config):
        (model,) = config.ai.models.single_models
        policy = model.decisions_config.policy
        (question,) = policy.questions
        if not question.HasField("operator_goal"):
            raise ValueError("Chat requires an operator goal policy")
        bounds = configured_pan_range(config, question)
        capabilities = goal_capabilities(policy, question, bounds)
        if question.operator_goal.directional_tracking:
            capabilities["center_subject"] = True
        super().__init__(open_tracking, capabilities)
        settings = model.decisions_config
        self.model = settings.model
        self.min_route_confidence = (
            settings.min_route_confidence
            if settings.HasField("min_route_confidence")
            else None
        )

    def status(self, report):
        feedback = self.feedback()
        if feedback.state == "failed":
            report["outcome"] = "failed"
            return f"Observation source failed: {self.failure}"
        if self.session is not None:
            report["last_result"] = next(
                (
                    copy.deepcopy(row)
                    for row in reversed(self.session.rows.values())
                    if "outcome" in row
                    and (
                        feedback.state not in {"completed", "clarification_required"}
                        or row["outcome"] == feedback.outcome
                    )
                ),
                None,
            )
        return {
            "opening": "Opening the observation source.",
            "closed": "Observation source closed.",
            "active": f"Active goal: {feedback.goal}",
            "completed": "Goal completed.",
            "clarification_required": (
                "Please clarify the goal or identify the subject in the image."
            ),
        }.get(feedback.state, "No active goal.")

    async def start_goal(
        self,
        goal,
        report,
        api,
        admissible,
        *,
        single_step=False,
        context=(),
        capability=None,
    ):
        revision = await self.activate(
            Goal(goal, single_step, context, capability),
            client=api,
            admissible=admissible,
        )
        report.update(goal=goal, goal_revision=revision)
        return f"Accepted goal: {goal}"
