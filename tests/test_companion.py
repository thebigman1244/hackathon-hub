from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.companion.bridge import Companion, Settings
from hub.companion.ledger import Ledger, cache_key, nanos, reservation_for
from hub.companion.provider import ENDPOINTS, PINNED_MODELS, Jev, ProviderError, payload_bytes
from hub.companion.web import create_local

HUB = "http://127.0.0.1:8765"
QUESTIONS = {
    "match": {"type": "noul", "instructions": "Does this mention the reporting endpoint?"},
    "kind": {
        "type": "choice",
        "instructions": "Which task does this describe?",
        "criteria": {"api": "Backend API", "page": "Frontend page"},
    },
    "severity": {
        "type": "score",
        "instructions": "How urgent is this for the upcoming demo?",
        "criteria": ["Can wait", "Needs attention before the demo"],
    },
}


def decisions(provider="openrouter"):
    result = {
        "model": PINNED_MODELS[provider],
        "answers": {
            "match": {"type": "noul", "noul": 0.11},
            "kind": {
                "type": "choice",
                "choice": "api",
                "confidence": 0.8,
                "probabilities": {"api": 0.9, "page": 0.1},
            },
            "severity": {
                "type": "score",
                "score": 0.9,
                "confidence": 0.8,
                "legend": {"0": "Can wait", "1": "Needs attention before the demo"},
                "probabilities": {"0": 0.1, "1": 0.9},
            },
        },
        "usage": {"input_tokens": 500, "output_tokens": 19},
    }
    if provider == "openrouter":
        result["usage"]["cost"] = 0.000020
        result["provider"] = "TypeSafe"
    return result


@pytest.mark.parametrize("provider", ["openrouter", "typesafe"])
def test_jev_contract_provider_routing_and_ordered_score(provider):
    fixture = decisions(provider)

    def mock(request):
        assert str(request.url) == ENDPOINTS[provider]
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer fixture-credential"
        assert json.loads(request.content)["model"] == PINNED_MODELS[provider]
        assert (
            json.loads(request.content)["questions"]["severity"]["criteria"]
            == QUESTIONS["severity"]["criteria"]
        )
        return httpx.Response(200, json=fixture)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            api = Jev(client, provider, "fixture-credential")
            raw = payload_bytes(provider, "Advisory evidence", QUESTIONS)
            return await api.decide(raw, QUESTIONS, 0.042)

    result = asyncio.run(exercise())
    assert result["status"] == "ok"
    assert result["answers"]["match"] == {"type": "noul", "noul": 0.11}
    assert result["answers"]["kind"]["choice"] == "api"
    assert result["answers"]["severity"]["legend"] == fixture["answers"]["severity"]["legend"]
    assert result["usage"]["input_tokens"] == 500
    assert result["usage"]["output_tokens"] == 19
    assert result["usage"]["estimated_usd"] == pytest.approx(0.000021)
    if provider == "openrouter":
        assert result["usage"]["provider_reported_usd"] == 0.000020
    else:
        assert "provider_reported_usd" not in result["usage"]


def test_jev_uncertainty_missing_fields_and_no_false_completion():
    async def request(fixture):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=fixture))
        ) as client:
            api = Jev(client, "openrouter", "fixture-secret")
            body = payload_bytes("openrouter", "Advisory evidence", QUESTIONS)
            return await api.decide(body, QUESTIONS, 0.042)

    fixture = decisions()
    fixture["answers"]["match"]["noul"] = 0.5
    result = asyncio.run(request(fixture))
    assert result["status"] == "abstain"
    assert result["answers"]["match"] == {"type": "noul", "noul": 0.5}
    del fixture["answers"]["kind"]["probabilities"]
    with pytest.raises(ProviderError) as error:
        asyncio.run(request(fixture))
    assert error.value.code == "malformed"
    assert error.value.input_tokens == 500
    assert not error.value.uncertain

    fixture = decisions()
    del fixture["usage"]
    with pytest.raises(ProviderError) as error:
        asyncio.run(request(fixture))
    assert error.value.uncertain


@pytest.mark.parametrize(
    ("status", "expected", "uncertain"),
    [
        (401, "auth_error", False),
        (402, "quota_exhausted", False),
        (429, "rate_limited", False),
        (529, "overloaded", True),
        (404, "unsupported_model", False),
    ],
)
def test_jev_http_errors_are_distinguished_without_echoing_provider_content(status, expected, uncertain):
    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    status,
                    json={"error": "fixture-secret"},
                    headers={"Retry-After": "2"},
                )
            )
        ) as client:
            api = Jev(client, "openrouter", "fixture-secret")
            await api.decide(payload_bytes("openrouter", "Evidence", QUESTIONS), QUESTIONS, 0.042)

    with pytest.raises(ProviderError) as error:
        asyncio.run(exercise())
    assert error.value.code == expected
    assert error.value.uncertain is uncertain
    assert "fixture-secret" not in str(error.value)
    if status == 429:
        assert error.value.retry_after == 2


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (httpx.ReadTimeout("billing ambiguous"), "timeout"),
        (httpx.ConnectError("connection refused"), "offline"),
    ],
)
def test_network_failures_are_distinguished_from_false(exception, expected):
    def mock(_request):
        raise exception

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            api = Jev(client, "openrouter", "fixture-secret")
            await api.decide(payload_bytes("openrouter", "Evidence", QUESTIONS), QUESTIONS, 0.042)

    with pytest.raises(ProviderError) as error:
        asyncio.run(exercise())
    assert error.value.code == expected
    assert error.value.uncertain == (expected == "timeout")


def job(name, project="demo"):
    return {
        "id": name,
        "attempt_id": f"attempt-{name}",
        "project_id": project,
        "task_id": "task",
        "operation": "jev.decide",
        "evidence_hash": "revision-a",
        "cache_key": "cache",
        "deadline": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
        "input": {"state": "Project evidence", "questions": QUESTIONS},
    }


def test_atomic_budget_shared_across_workers_restart_and_openrouter_reported_charge(tmp_path):
    path = tmp_path / "companion.sqlite3"
    ledger = Ledger(path)
    limits = Settings(daily_budget_usd=0.004, project_budget_usd=0.005, daily_calls=5).limits()

    def reserve(number):
        current_job = job(f"job{number}", f"project{number % 2}")
        return ledger.reserve(HUB, current_job, "openrouter", nanos(0.003), limits)[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        accepted = [item for item in pool.map(reserve, range(12)) if item is not None]
    assert len(accepted) == 1
    ledger.record(accepted[0], "sent")
    reopened = Ledger(path)
    reopened.recover()
    assert reopened.usage()["reserved_usd"] == pytest.approx(0.003)
    assert reopened.reserve(HUB, job("new"), "typesafe", nanos(0.002), limits)[0] is None

    reopened.record(
        accepted[0],
        "settled",
        {
            "input_tokens": 90,
            "output_tokens": 20,
            "estimated_usd": 0.000004,
            "provider_reported_usd": 0.0035,
        },
    )
    totals = reopened.usage()
    assert totals["reserved_usd"] == 0
    assert totals["reported_input_tokens"] == 90
    assert totals["estimated_usd"] == pytest.approx(0.000004)
    assert totals["provider_reported_usd"] == pytest.approx(0.0035)
    assert (
        reopened.reserve(HUB, job("higher-than-actual-remaining"), "openrouter", nanos(0.0006), limits)[
            0
        ]
        is None
    )


def test_recovery_replays_results_without_repeating_uncertain_requests(tmp_path):
    path = tmp_path / "companion.sqlite3"
    ledger = Ledger(path)
    first, second, completed = (job("preflight"), job("ambiguous"), job("complete"))
    limits = Settings().limits()
    for item in (first, second, completed):
        assert ledger.received(HUB, item)
        assert not ledger.received(HUB, item)
    for item in (second, completed):
        reservation, _ = ledger.reserve(HUB, item, "openrouter", nanos(0.002), limits)
        ledger.phase(HUB, item, "provider_requested")
        ledger.record(reservation, "sent")
    result = {"status": "ok", "answers": {"ok": {"type": "noul", "noul": 0.95}}}
    ledger.finish(HUB, completed, result, reservation, "settled")
    ledger.events(HUB, "demo", [{"id": 4, "kind": "saver.job.queued", "job_id": "one"}], 4)
    after = Ledger(path)
    after.recover()
    pending = {entry["id"]: value for entry, value in after.pending(HUB, "demo")}
    assert pending["ambiguous"]["uncertain"] and pending["ambiguous"]["provider_request"]
    assert not pending["preflight"]["uncertain"] and not pending["preflight"]["provider_request"]
    assert pending["complete"] == result
    assert after.usage()["reserved_usd"] == pytest.approx(0.002)
    assert after.get(f"cursor:{HUB}:demo") == 4
    after.recover()
    assert after.pending(HUB, "other") == []
    assert {entry["id"]: value for entry, value in after.pending(HUB, "demo")} == pending


def test_cache_key_uses_revision_scope_provider_and_order(tmp_path):
    ledger = Ledger(tmp_path / "companion.sqlite3")
    request = job("one")
    body = payload_bytes("openrouter", "Evidence", QUESTIONS)
    base = cache_key(HUB, request, "openrouter", body)
    ledger.cache(
        base,
        {
            "status": "ok",
            "model": PINNED_MODELS["openrouter"],
            "answers": {},
            "usage": {"input_tokens": 1},
        },
    )
    assert "usage" not in ledger.cached(base)
    assert (
        ledger.cached(cache_key(HUB, {**request, "evidence_hash": "updated"}, "openrouter", body))
        is None
    )
    assert ledger.cached(cache_key(HUB, {**request, "project_id": "other"}, "openrouter", body)) is None
    assert ledger.cached(cache_key(HUB, request, "typesafe", body)) is None
    reordered = {
        **QUESTIONS,
        "severity": {**QUESTIONS["severity"], "criteria": QUESTIONS["severity"]["criteria"][::-1]},
    }
    assert (
        ledger.cached(
            cache_key(HUB, request, "openrouter", payload_bytes("openrouter", "Evidence", reordered))
        )
        is None
    )


def test_control_panel_is_loopback_authenticated_and_write_only_for_keys(tmp_path):
    ledger = Ledger(tmp_path / "local.sqlite3")
    companion = Companion(ledger, Settings(hub_url=HUB))
    app = create_local(companion, tmp_path, 8768, "fixture-unlock")
    origin = "http://127.0.0.1:8768"
    with TestClient(app, base_url=origin) as client:
        assert client.get("/api/local/status").status_code == 401
        assert client.post("/api/local/session", json={"access": "fixture-unlock"}).status_code == 403
        assert (
            client.post(
                "/api/local/session",
                headers={"Origin": origin},
                json={"access": "fixture-unlock"},
            ).status_code
            == 204
        )
        assert (
            client.post(
                "/api/local/configure",
                headers={"Origin": "https://outside.invalid"},
                json={"daily_calls": 2},
            ).status_code
            == 403
        )
        response = client.post(
            "/api/local/configure",
            headers={"Origin": origin},
            json={
                "openrouter_key": "fixture-openrouter-secret",
                "extension_token": "fixture-extension-secret",
            },
        )
        assert response.status_code == 200
        assert response.json()["provider_configured"] and response.json()["extension_configured"]
        assert "fixture-openrouter-secret" not in response.text
        assert "fixture-extension-secret" not in response.text
        assert "fixture" not in json.dumps(ledger.get("configuration"))
        wrong = client.post(
            "/api/local/configure",
            headers={"Origin": origin},
            json={"openrouter_key": {"private": "secret"}},
        )
        assert wrong.status_code == 422 and "private" not in wrong.text


def test_bridge_fencing_and_budget_prevent_outbound_provider_calls(tmp_path):
    ledger = Ledger(tmp_path / "companion.sqlite3")
    denied = job("fenced")
    ledger.received(HUB, denied)
    companion = Companion(
        ledger,
        Settings(hub_url=HUB, extension_token="fixture-extension", openrouter_key="fixture-openrouter"),
    )
    calls = []

    def hub_transport(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"current": False, "state": "cancelled"})

    def provider_transport(_request):
        pytest.fail("A fenced job must never reach Jev")

    async def execute():
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(hub_transport)) as hub,
            httpx.AsyncClient(transport=httpx.MockTransport(provider_transport)) as provider,
        ):
            await companion._process(hub, provider, denied)

    asyncio.run(execute())
    assert calls == ["/api/extensions/v1/jobs/fenced/requested"]
    assert ledger.pending(HUB, "demo")[0][1]["error_code"] == "claim_lost"
    assert ledger.usage()["reserved_usd"] == 0
    assert reservation_for(b"conservative", 0.000001) == reservation_for(b"conservative", 0.042)


def test_confirmed_reconciliation_is_audited_without_changing_reported_usage(tmp_path):
    path = tmp_path / "companion.sqlite3"
    ledger = Ledger(path)
    lost = job("unknown")
    assert ledger.received(HUB, lost)
    limits = Settings(daily_budget_usd=0.004, project_budget_usd=0.005).limits()
    reservation, _ = ledger.reserve(HUB, lost, "openrouter", nanos(0.003), limits)
    ledger.record(reservation, "sent")
    ledger.recover()
    unresolved = ledger.uncertain_reservations()
    assert unresolved == [
        {
            "id": reservation,
            "project": "demo",
            "job_id": "unknown",
            "attempt_id": "attempt-unknown",
            "provider": "openrouter",
            "at": unresolved[0]["at"],
            "reserved_usd": 0.003,
        }
    ]
    assert datetime.fromisoformat(unresolved[0]["at"]).tzinfo
    assert ledger.reserve(HUB, job("before-confirmation"), "openrouter", nanos(0.002), limits)[0] is None

    reopened = Ledger(path)
    reopened.reconcile(reservation, Decimal("0.001"), "provider_activity")
    assert reopened.uncertain_reservations() == []
    assert reopened.usage()["reserved_usd"] == 0
    assert reopened.usage()["operator_reconciled_usd"] == 0.001
    assert reopened.usage()["provider_reported_usd"] is None
    assert reopened.pending(HUB, "demo")[0][1]["uncertain"]
    assert reopened.reserve(HUB, job("allowed-after-confirmation"), "openrouter", nanos(0.002), limits)[
        0
    ]
    assert (
        reopened.reserve(HUB, job("would-exceed-limit"), "openrouter", nanos(0.002), limits)[0] is None
    )
    with pytest.raises(ValueError, match="No unresolved reservation"):
        reopened.reconcile(reservation, Decimal("0"), "provider_activity")
