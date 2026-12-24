from dataclasses import asdict

from ai.inference.agent import AgentDecision, AgentError, AgentRequest
from ai.models.openai_decisions.client import DecisionError, ask_choice


class OpenAIDecisionsAgent:
    def __init__(self, api, model):
        self.api = api
        self.model = model

    async def decide(self, request: AgentRequest) -> AgentDecision:
        instructions = (
            "Which capability best handles the current operator message? "
            "Choose by the operator's intended outcome, including politely worded "
            "requests. Use history only to resolve a reference. Clarify when the "
            "intended action or its required object is genuinely unclear."
        )
        context = {"previous_turns": list(request.history)}
        if request.capabilities is not None:
            context["capabilities"] = request.capabilities
            instructions = (
                "Classify the current operator message. Which offered capability does "
                "the operator request? An ongoing instruction starts a goal. A request "
                "for information about this image observes it. Choose stop_goal when "
                "asked to stop moving. Use history to resolve references. Choose "
                "clarify when a necessary detail is missing and unsupported for "
                "actions the configured robot cannot perform."
            )
        if request.feedback is not None:
            context["active_goal"] = request.feedback.goal
            context["progress"] = asdict(request.feedback)
        try:
            decision = await ask_choice(
                self.api,
                model=self.model,
                name=(
                    "operator_intent"
                    if request.capabilities is not None
                    else "operator_intent_" + request.turn_id
                ),
                instructions=instructions,
                choices=request.routes,
                content=[
                    {"type": "input_json", "data": context},
                    {"type": "input_text", "text": request.message},
                ],
            )
        except DecisionError as error:
            raise AgentError(
                error.reason,
                details={
                    "request_id": error.request_id,
                    "tokens": error.tokens.get("total_tokens"),
                },
            ) from error
        return AgentDecision(
            decision.choice,
            decision.confidence,
            {
                "request_id": decision.request_id,
                "tokens": decision.tokens.get("total_tokens"),
                "probabilities": decision.probabilities,
            },
        )
