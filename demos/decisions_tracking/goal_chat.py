import copy

from ai.inference.agent import Goal
from ai.inference.goals import GoalController
from ai.inference.named_action_policy import goal_capabilities


class GoalChat(GoalController):
    def __init__(self, open_tracking, config, *, action_range_rad=None):
        (model,) = config.ai.models.single_models
        policy = model.openai_decisions_config.policy
        (question,) = policy.questions
        if not question.HasField("operator_goal"):
            raise ValueError("Chat requires an operator goal policy")
        capabilities = goal_capabilities(policy, question, action_range_rad)
        self.action_routes = dict(
            set_goal=(
                "Start or change continuous tracking, monitoring, framing, "
                "or another ongoing task."
            ),
            act_once="Perform one deliberate movement of the head.",
        )
        if question.operator_goal.directional_tracking:
            capabilities["center_subject"] = True
            self.action_routes["center_subject"] = (
                "Follow or track a subject and keep it centered horizontally. "
                "Use for ordinary following unless another framing is requested."
            )
            self.action_routes["set_goal"] = (
                "Maintain off-center framing, monitor without centering, "
                "or perform another ongoing task that does not center a subject."
            )
        super().__init__(open_tracking, capabilities)
        settings = model.openai_decisions_config
        self.model = settings.model
        self.min_route_confidence = (
            settings.min_route_confidence
            if settings.HasField("min_route_confidence")
            else None
        )

    def unsupported(self):
        caps = self.capabilities
        steps = ", ".join(
            name for name, action in caps["actions"].items() if "step_rad" in action
        )
        return (
            "I can read the camera and joint position and use these bounded "
            f"movements: {steps}. This setup cannot carry out that request."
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
