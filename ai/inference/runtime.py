from __future__ import annotations

import copy
import logging
import math
import time
from abc import abstractmethod
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial

from ai.inference.adapter import InferenceAdapter
from ai.inference.named_action_policy import (
    ChoiceAnswer,
    NoCommand,
    PolicyResult,
    TrackingThresholds,
    bind_question,
    map_answer,
    sample_ids,
)
from ai.inference.policy_session import Evaluation, PolicySession
from ai.inference.types import ActionCommand, ActionSequence, AdapterSpec, TriggerMode


@dataclass(frozen=True)
class Prediction:
    answer: ChoiceAnswer | NoCommand
    details: dict


class ChoicePolicyAdapter(InferenceAdapter):
    @property
    @abstractmethod
    def settings(self):
        raise NotImplementedError

    def spec(self):
        return AdapterSpec(named_action_policy=self.settings.policy.requirements)

    def on_observation(self, observation):
        raise ValueError(
            "A named action policy requires explicit sample and command bindings"
        )

    @abstractmethod
    def predictor(self, settings, client):
        raise NotImplementedError

    def session(self, **bindings):
        return PolicyRuntime(self).session(**bindings)


async def _evaluate(settings, predict, latest_feedback, clock, request):
    def finish(outcome, details, choice=None):
        return Evaluation(
            PolicyResult(request.id, sample_ids(request), outcome, choice=choice),
            details,
        )

    question = bind_question(settings.policy, request)
    if isinstance(question, NoCommand):
        return finish(question, {})
    prediction = await predict(request, copy.deepcopy(question))
    answer = prediction.answer
    if isinstance(answer, NoCommand):
        return finish(answer, prediction.details)
    if not isinstance(answer, ChoiceAnswer):
        return finish(NoCommand.MISMATCHED_ANSWER, prediction.details)
    latest = (
        latest_feedback() if question.HasField("tracking") and latest_feedback else None
    )
    outcome = map_answer(
        settings.policy,
        request,
        question,
        answer,
        latest=latest,
        now_ns=clock(),
        max_age_ns=settings.max_receipt_age_ms * 1_000_000,
    )
    return finish(outcome, prediction.details, answer.label)


class PolicyRuntime:
    def __init__(self, adapter, *, clock=time.monotonic_ns, validate_spec=None):
        self._clock = clock
        self._validate_spec = validate_spec
        self._expires_ns = 0
        self._session = None
        self._session_settings = None
        self.adapter = adapter
        self.spec = None
        self._steps = deque()
        self._active = False

    def start(self):
        if self._active:
            raise RuntimeError("Policy is already running")
        self._active = True
        try:
            self.adapter.validate()
            self.adapter.initialize()
            self.spec = self.adapter.spec()
            if self._validate_spec is not None:
                self._validate_spec(self.spec)
            if (
                self.spec.HasField("named_action_policy")
                and self.spec.trigger_mode != TriggerMode.EVENT
            ):
                raise ValueError("Named action policies require EVENT trigger mode")
            if self.spec.trigger_mode == TriggerMode.TICK and not (
                math.isfinite(self.spec.tick_hz) and self.spec.tick_hz > 0
            ):
                raise ValueError("TICK trigger mode requires a finite positive tick_hz")
            return self.spec
        except BaseException:
            try:
                self.close()
            except Exception as error:
                logging.exception("Policy cleanup failed: %s", error)
            raise

    def cancel_pending(self):
        self._steps.clear()
        if self._session is not None:
            self._session.cancel_pending()

    def set_tracking_thresholds(self, thresholds: TrackingThresholds):
        if not isinstance(thresholds, TrackingThresholds):
            raise TypeError("Expected tracking thresholds")
        if self._session_settings is None:
            raise RuntimeError("No active named action policy")
        settings, provider = self._session_settings
        if thresholds == TrackingThresholds.from_settings(settings):
            return
        self.cancel_pending()
        thresholds.apply_to(settings)
        provider.min_confidence = thresholds.min_confidence

    def close(self):
        if self._session is not None:
            self._session.stop()
            return
        if self._active:
            self._active = False
            self._steps.clear()
            self.adapter.close()

    def _check_scalar(self):
        if not self._active or self.spec.HasField("named_action_policy"):
            raise RuntimeError("No active numeric policy")

    def _commands(self, output, *, on_tick):
        if output is None:
            return None
        sequence = isinstance(output, ActionSequence)
        steps = output.steps if sequence else (output,)
        if not isinstance(steps, (tuple, list)):
            raise ValueError("Expected a sequence of action steps")
        if sequence and (
            self.spec.trigger_mode != TriggerMode.TICK
            or not steps
            or type(output.expires_monotonic_ns) is not int
        ):
            raise ValueError(
                "Action sequences require a tick rate and at least one step"
            )
        count = self.adapter.publisher_count
        for step in steps:
            if not isinstance(step, (tuple, list)) or (sequence and not step):
                raise ValueError("Invalid action step")
            for cmd in step:
                if (
                    not isinstance(cmd, ActionCommand)
                    or type(cmd.publisher_index) is not int
                    or not 0 <= cmd.publisher_index < count
                    or type(cmd.normalized) is not bool
                    or isinstance(cmd.value, bool)
                    or not math.isfinite(cmd.value)
                    or (cmd.normalized and not -1 <= cmd.value <= 1)
                ):
                    raise ValueError("Invalid scalar command")
        self._steps.clear()
        if not sequence:
            return output
        self._expires_ns = output.expires_monotonic_ns
        self._steps.extend(tuple(step) for step in steps)
        return self._next_step() if on_tick else None

    def _next_step(self):
        if self._clock() >= self._expires_ns:
            self._steps.clear()
            return None
        return self._steps.popleft()

    def submit(self, observation):
        self._check_scalar()
        try:
            return self._commands(
                self.adapter.on_observation(observation), on_tick=False
            )
        except Exception:
            self._steps.clear()
            raise

    def tick(self):
        self._check_scalar()
        if self.spec.trigger_mode != TriggerMode.TICK:
            raise RuntimeError("Policy is not tick driven")
        if self._steps:
            return self._next_step()
        return self._commands(self.adapter.on_tick(), on_tick=True)

    @asynccontextmanager
    async def session(
        self,
        *,
        run,
        config_id,
        record,
        sink,
        client=None,
        clock=None,
        latest_feedback=None,
        schedule_at=None,
    ):
        if clock is None:
            clock = self._clock
        spec = self.start()
        try:
            if not spec.HasField("named_action_policy"):
                raise ValueError("Expected a named action policy")
            settings = copy.deepcopy(self.adapter.settings)
            if settings.policy.requirements != spec.named_action_policy:
                raise ValueError("Policy requirements changed after initialization")
            provider = copy.deepcopy(settings)
            async with self.adapter.predictor(provider, client) as predict:
                session = PolicySession(
                    run=run,
                    config=config_id,
                    deadline_ms=settings.deadline_ms,
                    max_receipt_age_ms=settings.max_receipt_age_ms,
                    evaluate=partial(
                        _evaluate, settings, predict, latest_feedback, clock
                    ),
                    record=record,
                    sink=sink,
                    clock=clock,
                    schedule_at=schedule_at,
                )
                self._session = session
                self._session_settings = settings, provider
                try:
                    yield session
                finally:
                    try:
                        await session.close()
                    finally:
                        self._session = None
                        self._session_settings = None
        finally:
            self.close()
