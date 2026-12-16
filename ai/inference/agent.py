from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Goal:
    instruction: str
    single_step: bool = False
    context: tuple[dict, ...] = ()
    capability: str | None = None


@dataclass(frozen=True)
class GoalFeedback:
    state: str
    goal: str | None = None
    revision: int = 0
    outcome: str | None = None


@dataclass(frozen=True)
class AgentRequest:
    turn_id: str
    message: str
    routes: dict[str, str]
    history: tuple[dict, ...] = ()
    capabilities: dict | None = None
    feedback: GoalFeedback | None = None


@dataclass(frozen=True)
class AgentDecision:
    route: str
    confidence: float
    details: dict = field(default_factory=dict)
    instruction: str | None = None


class Agent(Protocol):
    async def decide(self, request: AgentRequest) -> AgentDecision: ...


class AgentError(ValueError):
    def __init__(self, reason, *, details=None):
        super().__init__(reason)
        self.reason = reason
        self.details = details or {}


class InvalidDecision(AgentError):
    pass


async def select_capability(agent: Agent, request: AgentRequest) -> AgentDecision:
    decision = await agent.decide(copy.deepcopy(request))
    if (
        not isinstance(decision, AgentDecision)
        or type(decision.route) is not str
        or decision.route not in request.routes
        or type(decision.confidence) not in (float, int)
        or not 0 <= decision.confidence <= 1
        or not isinstance(decision.details, dict)
    ):
        raise InvalidDecision(
            "Agent returned an unavailable capability or invalid confidence"
        )
    instruction = decision.instruction
    if instruction is not None and (
        decision.route not in {"set_goal", "act_once"}
        or not isinstance(instruction, str)
        or not instruction.strip()
        or len(instruction) > 2000
    ):
        raise InvalidDecision("Invalid agent goal")
    return decision
