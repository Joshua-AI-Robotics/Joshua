from collections.abc import Mapping
from dataclasses import dataclass

from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError

from ai.models.decisions.choice import decode_choice


class DecisionError(ValueError):
    def __init__(self, reason, request_id=None, tokens=None, http_status=None):
        super().__init__(reason)
        self.reason = reason
        self.request_id = request_id
        self.tokens = tokens or {}
        self.http_status = http_status


@dataclass(frozen=True)
class Decision:
    choice: str
    confidence: float
    request_id: str | None
    tokens: dict
    probabilities: dict[str, float]


async def ask_choice(api, *, model, name, instructions, choices, content):
    options = [
        (
            {"value": label, "description": choices[label]}
            if isinstance(choices, Mapping) and choices[label]
            else {"value": label}
        )
        for label in choices
    ]
    labels = [option["value"] for option in options]
    if (
        isinstance(choices, str)
        or not 2 <= len(labels) <= 255
        or not all(isinstance(label, str) and label.strip() for label in labels)
        or len(set(labels)) != len(labels)
    ):
        raise ValueError("Expected 2..255 distinct choices")
    try:
        raw = await api.decisions.with_raw_response.create(
            model=model,
            input=[{"role": "user", "content": content}],
            questions=[
                {
                    "type": "choice",
                    "name": name,
                    "instructions": instructions,
                    "choices": options,
                }
            ],
        )
    except APITimeoutError as exc:
        raise DecisionError("expired") from exc
    except RateLimitError as exc:
        raise DecisionError(
            "rate_limited", exc.request_id, http_status=exc.status_code
        ) from exc
    except APIStatusError as exc:
        raise DecisionError(
            "provider_failed", exc.request_id, http_status=exc.status_code
        ) from exc
    except APIConnectionError as exc:
        raise DecisionError("provider_failed") from exc
    request_id = raw.headers.get("x-request-id")
    try:
        response = raw.http_response.json()
    except (ValueError, RecursionError) as exc:
        raise DecisionError("malformed_response", request_id, {}) from exc
    if not isinstance(response, dict) or response.get("model") != model:
        raise DecisionError("malformed_response", request_id, {})
    usage = response.get("usage")
    tokens = {
        k: usage[k]
        for k in ("input_tokens", "output_tokens", "total_tokens")
        if isinstance(usage, dict) and type(usage.get(k)) is int
    }
    answers = response.get("answers")
    if not isinstance(answers, list) or len(answers) != 1:
        raise DecisionError("malformed_response", request_id, tokens)
    answer = answers[0]
    try:
        choice = decode_choice(name, labels, answer, threshold=0)
    except ValueError as exc:
        raise DecisionError(str(exc), request_id, tokens) from exc
    return Decision(
        choice,
        answer["confidence"],
        request_id,
        tokens,
        {item["value"]: item["probability"] for item in answer["probabilities"]},
    )
