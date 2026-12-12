"""Small text-only adapters for Jev's typed decision endpoints."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

ProviderName = Literal["openrouter", "typesafe"]
PINNED_MODELS = {"openrouter": "typesafe/jev-1.14-20261014", "typesafe": "jev-1.14.0"}
ENDPOINTS = {
    "openrouter": "https://openrouter.ai/api/alpha/decisions",
    "typesafe": "https://api.typesafe.ai/v1/systemone",
}
DEFAULT_PRICE = 0.042
PRICING_DATE = "2026-12-11"
MAX_PAYLOAD_BYTES = 16_384
MAX_RESPONSE_BYTES = 131_072


@dataclass
class ProviderError(Exception):
    code: str
    reason: str
    uncertain: bool = False
    retry_after: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    reported_usd: float | None = None


class StrictResponse(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class Usage(StrictResponse):
    input_tokens: Annotated[int, Field(ge=0, le=1_000_000)]
    output_tokens: Annotated[int, Field(ge=0, le=1_000_000)]
    cost: Annotated[float, Field(ge=0, le=10_000, allow_inf_nan=False)] | None = None


Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Noul(StrictResponse):
    type: Literal["noul"]
    noul: Probability


class Choice(StrictResponse):
    type: Literal["choice"]
    choice: str
    confidence: Probability
    probabilities: dict[str, Probability]


class Score(StrictResponse):
    type: Literal["score"]
    score: Annotated[float, Field(allow_inf_nan=False)]
    confidence: Probability
    legend: dict[str, str] | None = None
    probabilities: dict[str, Probability]


class Refusal(StrictResponse):
    type: Literal["refusal"]


class DecisionResponse(StrictResponse):
    model: str | None = None
    answers: dict[str, Annotated[Noul | Choice | Score | Refusal, Field(discriminator="type")]]


def _ensure_distribution(distribution: dict[str, float], expected: set[str]) -> None:
    if distribution.keys() != expected or abs(sum(distribution.values()) - 1) > 0.015:
        raise ValueError("Invalid probability distribution")


def validate_response(data: dict, questions: dict, provider: ProviderName, price: float) -> dict:
    try:
        usage = Usage.model_validate(data["usage"])
    except (KeyError, TypeError, ValidationError):
        raise ProviderError("malformed", "Jev did not provide valid token usage.", True) from None

    try:
        result = _decision_response(data, questions, provider)
    except (TypeError, ValueError, ValidationError):
        raise ProviderError(
            "malformed",
            "Jev returned an invalid or incomplete typed answer.",
            False,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            reported_usd=usage.cost if provider == "openrouter" else None,
        ) from None

    result["usage"] = {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "estimated_usd": usage.input_tokens * price / 1_000_000,
    }
    if provider == "openrouter" and usage.cost is not None:
        result["usage"]["provider_reported_usd"] = usage.cost
    return result


def _decision_response(data: dict, questions: dict, provider: ProviderName) -> dict:
    payload = DecisionResponse.model_validate(data)
    expected_model = PINNED_MODELS[provider]
    if provider == "typesafe" and payload.model != expected_model:
        raise ValueError("Unexpected model")
    if provider == "openrouter" and payload.model not in (None, expected_model, "typesafe/jev-1.14"):
        raise ValueError("Unexpected model")
    if provider == "openrouter" and data.get("provider") not in (None, "TypeSafe", "TypeSafe (ZDR)"):
        raise ValueError("Unexpected provider")
    if set(payload.answers) != set(questions):
        raise ValueError("Missing or unexpected question IDs")
    answers: dict = {}
    abstained = []
    for name, question in questions.items():
        answer = payload.answers[name]
        if isinstance(answer, Refusal):
            abstained.append(name)
            continue
        if answer.type != question["type"]:
            raise ValueError("Wrong answer type")
        if isinstance(answer, Noul):
            if 0.4 < answer.noul < 0.6:
                abstained.append(name)
        elif isinstance(answer, Choice):
            expected = set(question["criteria"])
            _ensure_distribution(answer.probabilities, expected)
            if answer.choice not in expected:
                raise ValueError("Unknown choice")
            top, second = sorted(answer.probabilities.values(), reverse=True)[:2]
            if answer.confidence < 0.5 or top == second or answer.probabilities[answer.choice] != top:
                abstained.append(name)
        else:
            legend = {str(index): level for index, level in enumerate(question["criteria"])}
            _ensure_distribution(answer.probabilities, set(legend))
            if answer.legend is not None and answer.legend != legend:
                raise ValueError("Score legend changed")
            if provider == "typesafe" and answer.legend is None:
                raise ValueError("The documented TypeSafe legend is missing")
            if not 0 <= answer.score <= len(legend) - 1:
                raise ValueError("Score outside rubric")
            if answer.confidence < 0.5:
                abstained.append(name)
            answer.legend = legend
        answers[name] = answer.model_dump(exclude_none=True)
    result = {"status": "abstain" if abstained else "ok", "answers": answers}
    if payload.model is not None:
        result["model"] = payload.model
    if abstained:
        result["reason"] = "Jev abstained or returned low confidence. Review the source evidence."
    return result


def payload_bytes(provider: ProviderName, state: str, questions: dict) -> bytes:
    raw = json.dumps(
        {"model": PINNED_MODELS[provider], "state": state, "questions": questions},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode()
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise ProviderError(
            "evidence_too_large", "The hosted request exceeds the companion's 16 KiB limit."
        )
    return raw


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except ValueError:
        try:
            return max(0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _http_error(status: int, retry_after: str | None) -> ProviderError:
    if status in (401, 403):
        return ProviderError("auth_error", "The selected provider rejected this credential.")
    if status == 402:
        return ProviderError(
            "quota_exhausted", "The provider reported exhausted credits or a spending limit."
        )
    if status == 429:
        return ProviderError(
            "rate_limited", "Jev is rate limiting requests.", False, _retry_after(retry_after)
        )
    if status in (503, 529):
        return ProviderError("overloaded", "The Jev endpoint is overloaded.", True)
    if status == 404:
        return ProviderError("unsupported_model", "The endpoint or pinned model is unavailable.")
    if status in (400, 413, 415, 422):
        return ProviderError("provider_error", "The provider rejected the request format or model.")
    return ProviderError("provider_error", f"The provider returned HTTP {status}.", status >= 500)


class Jev:
    def __init__(self, client: httpx.AsyncClient, provider: ProviderName, key: str):
        self.client = client
        self.provider = provider
        self.headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    async def _request(
        self, method: str, url: str, body: bytes | None = None, timeout: float = 12
    ) -> dict:
        try:
            async with self.client.stream(
                method, url, content=body, headers=self.headers, timeout=timeout, follow_redirects=False
            ) as response:
                if response.status_code >= 300:
                    raise _http_error(response.status_code, response.headers.get("Retry-After"))
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE_BYTES:
                        raise ProviderError(
                            "malformed", "The provider response exceeded the size limit.", True
                        )
        except httpx.TimeoutException:
            raise ProviderError("timeout", "The hosted request timed out.", method == "POST") from None
        except httpx.ConnectError:
            raise ProviderError("offline", "Could not connect to the selected provider.") from None
        except httpx.HTTPError:
            raise ProviderError(
                "offline", "The connection to the selected provider failed.", method == "POST"
            ) from None
        try:
            parsed = json.loads(data)
        except (ValueError, UnicodeError, RecursionError):
            raise ProviderError(
                "malformed", "The provider returned invalid JSON.", method == "POST"
            ) from None
        if not isinstance(parsed, dict):
            raise ProviderError(
                "malformed", "The provider returned an unexpected document.", method == "POST"
            )
        return parsed

    async def check(self) -> None:
        if self.provider == "openrouter":
            data = await self._request("GET", "https://openrouter.ai/api/v1/key", timeout=6)
            if not isinstance(data.get("data"), dict):
                raise ProviderError("malformed", "Could not verify the OpenRouter credential.")
            if data["data"].get("limit_remaining") == 0:
                raise ProviderError(
                    "quota_exhausted", "OpenRouter reports no key spending budget remains."
                )
            catalog = await self._request(
                "GET", "https://openrouter.ai/api/v1/models?output_modalities=decisions", timeout=6
            )
            models = catalog.get("data")
            if not isinstance(models, list):
                raise ProviderError("malformed", "Could not verify OpenRouter's typed model catalog.")
            pinned = PINNED_MODELS["openrouter"]
            if not any(
                isinstance(item, dict) and pinned in (item.get("id"), item.get("canonical_slug"))
                for item in models
            ):
                raise ProviderError(
                    "unsupported_model", "OpenRouter does not list the pinned Decisions model."
                )
            return
        data = await self._request("GET", "https://api.typesafe.ai/v1/models", timeout=6)
        models = data.get("models")
        if not isinstance(models, list):
            raise ProviderError("malformed", "Could not verify the direct TypeSafe model list.")
        if not any(
            isinstance(item, dict) and item.get("name") == PINNED_MODELS[self.provider]
            for item in models
        ):
            raise ProviderError(
                "unsupported_model", "The direct TypeSafe account does not list the pinned model."
            )

    async def decide(self, body: bytes, questions: dict, price: float, timeout: float = 12) -> dict:
        started = monotonic()
        data = await self._request("POST", ENDPOINTS[self.provider], body, timeout=timeout)
        result = validate_response(data, questions, self.provider, price)
        result["latency_ms"] = round((monotonic() - started) * 1_000)
        return result
