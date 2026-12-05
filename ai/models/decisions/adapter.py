from __future__ import annotations

import asyncio
import base64
import copy
import io
import json
import time
from contextlib import asynccontextmanager
from functools import partial

from openai import AsyncOpenAI
from PIL import Image

from ai.inference.adapter import InferenceAdapter
from ai.inference.motor_policy import (
    ChoiceAnswer,
    NoCommand,
    PolicyResult,
    bind_question,
    goal_capabilities,
    map_answer,
    question_instructions,
    sample_ids,
)
from ai.inference.policy_session import Evaluation, PolicySession
from ai.inference.proto.motor_policy_pb2 import MotorPolicy
from ai.inference.types import AdapterSpec
from ai.models.decisions.client import DecisionError, ask_choice


def rgb_image_url(frame):
    buffer = io.BytesIO()
    with Image.frombytes("RGB", (frame.width, frame.height), frame.pixels) as image:
        image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode(
        "ascii"
    )


def _request_content(settings, request):
    policy = settings.policy
    question = bind_question(policy, request)
    if isinstance(question, NoCommand):
        return question, None
    kinds = {item.name: item.kind for item in policy.requirements.evidence}
    samples = {s.name: s for s in request.evidence}
    content = []
    for name in question.inputs:
        value = samples[name].payload
        content.append({"type": "input_text", "text": name})
        if kinds[name] == MotorPolicy.Evidence.RGB8:
            content.append({"type": "input_image", "image_url": rgb_image_url(value)})
        elif kinds[name] == MotorPolicy.Evidence.JSON:
            data = json.loads(value)
            if not (
                isinstance(data, dict)
                or isinstance(data, list)
                and all(isinstance(v, dict) for v in data)
            ):
                return NoCommand.INVALID_EVIDENCE, None
            content.append({"type": "input_json", "data": data})
        else:
            content.append({"type": "input_text", "text": value})
    if request.measured is not None:
        measured = request.measured
        content.append(
            {
                "type": "input_json",
                "data": {
                    "measured_position": {
                        "joint": measured.joint_name,
                        "value": measured.value,
                        "unit": MotorPolicy.Joint.Unit.Name(measured.unit),
                    }
                },
            }
        )
    return question, content


async def _evaluate(
    settings, api, request, *, latest_feedback=None, clock=time.monotonic_ns
):
    details = {"model": settings.model}

    def finish(outcome, choice=None):
        return Evaluation(
            PolicyResult(request.id, sample_ids(request), outcome, choice=choice),
            details,
        )

    encoding = asyncio.create_task(
        asyncio.to_thread(_request_content, settings, request)
    )
    try:
        question, body = await asyncio.shield(encoding)
    except asyncio.CancelledError:
        await encoding
        raise
    if body is None:
        return finish(question)
    labels = [choice.label for choice in question.choices]
    if question.HasField("operator_goal"):
        capabilities = goal_capabilities(
            settings.policy, question, request.action_range_rad, request.measured.value
        )
        labels = list(capabilities["actions"])
        if len(labels) < 2:
            return finish(NoCommand.NO_COMMAND)
        body.append({"type": "input_json", "data": {"capabilities": capabilities}})
    try:
        decision = await ask_choice(
            api,
            model=settings.model,
            name=question.id,
            instructions=question_instructions(question),
            choices=labels,
            content=body,
        )
    except DecisionError as exc:
        details.update(api_request_id=exc.request_id, tokens=exc.tokens)
        if exc.http_status is not None:
            details["http_status"] = exc.http_status
        return finish(NoCommand(exc.reason))
    details.update(
        choice=decision.choice,
        confidence=decision.confidence,
        api_request_id=decision.request_id,
        tokens=decision.tokens,
    )
    if decision.confidence < settings.min_confidence:
        return finish(NoCommand.LOW_CONFIDENCE)
    latest = (
        latest_feedback() if question.HasField("tracking") and latest_feedback else None
    )
    return finish(
        map_answer(
            settings.policy,
            request,
            question,
            ChoiceAnswer(request.id, question.id, decision.choice),
            latest=latest,
            now_ns=clock(),
            max_age_ns=settings.max_receipt_age_ms * 1_000_000,
        ),
        decision.choice,
    )


class DecisionsAdapter(InferenceAdapter):
    def spec(self):
        return AdapterSpec(
            motor_policy=self._single_model.decisions_config.policy.requirements
        )

    def on_observation(self, observation):
        raise ValueError("Decisions requires a named motor-policy session")

    @asynccontextmanager
    async def session(
        self,
        *,
        run,
        config_id,
        record,
        sink,
        client=None,
        clock=time.monotonic_ns,
        latest_feedback=None,
        schedule_at=None,
    ):
        settings = copy.deepcopy(self._single_model.decisions_config)
        options = dict(
            max_retries=settings.max_attempts - 1, timeout=settings.deadline_ms / 1000
        )
        api = (
            AsyncOpenAI(**options) if client is None else client.with_options(**options)
        )

        session = PolicySession(
            run=run,
            config=config_id,
            deadline_ms=settings.deadline_ms,
            max_receipt_age_ms=settings.max_receipt_age_ms,
            evaluate=partial(
                _evaluate, settings, api, latest_feedback=latest_feedback, clock=clock
            ),
            record=record,
            sink=sink,
            clock=clock,
            schedule_at=schedule_at,
        )
        try:
            yield session
        finally:
            try:
                await session.close()
            finally:
                if client is None:
                    await api.close()
