"""Outbound bridge for manual-mode MCP saver jobs."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
from contextlib import suppress
from datetime import UTC, date, datetime
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..store import redact
from .ledger import Ledger, cache_key, reservation_for
from .provider import (
    DEFAULT_PRICE,
    PINNED_MODELS,
    PRICING_DATE,
    Jev,
    ProviderError,
    ProviderName,
    payload_bytes,
)

SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
SAVER_SECRET = re.compile(r"\b(?:hhub_extension_|sk-or-v1-|sk-ts-)[A-Za-z0-9_-]{16,}\b")
HEARTBEAT_SECONDS = 5
POLL_SECONDS = 1.0
LEASE_RENEW_SECONDS = 4
DEFAULT_HUB_ORIGIN = "http://127.0.0.1:8000"
BLOCKING_PROVIDER_STATES = {
    "missing_key",
    "auth_error",
    "quota_exhausted",
    "unsupported_model",
    "malformed",
}


def hub_origin(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        port = parsed.port
        if (
            hostname is None
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
            or any(char.isspace() for char in parsed.netloc)
        ):
            raise ValueError
    except ValueError:
        raise ValueError("Enter the Hub origin without credentials, path, query or fragment.") from None
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and hostname in ("localhost", "127.0.0.1", "::1")
    ):
        raise ValueError("Remote Hub connections require HTTPS.")
    host = f"[{hostname}]" if ":" in hostname else hostname
    return urlunsplit((parsed.scheme, host if port is None else f"{host}:{port}", "", "", ""))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hub_url: str = DEFAULT_HUB_ORIGIN
    extension_token: str = Field(default="", repr=False, exclude=True, max_length=512)
    openrouter_key: str = Field(default="", repr=False, exclude=True, max_length=512)
    typesafe_key: str = Field(default="", repr=False, exclude=True, max_length=512)
    provider: ProviderName = "openrouter"
    daily_calls: Annotated[int, Field(ge=0, le=300)] = 50
    per_task_calls: Annotated[int, Field(ge=0, le=50)] = 8
    daily_budget_usd: Annotated[float, Field(ge=0, le=10, allow_inf_nan=False)] = 0.25
    project_budget_usd: Annotated[float, Field(ge=0, le=20, allow_inf_nan=False)] = 0.05
    parallel_requests: Annotated[int, Field(ge=1, le=4)] = 2
    input_usd_per_million: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)] = DEFAULT_PRICE
    pricing_date: date = date.fromisoformat(PRICING_DATE)

    @field_validator("hub_url")
    @classmethod
    def validate_hub_url(cls, value: str) -> str:
        return hub_origin(value)

    @field_validator("extension_token", "openrouter_key", "typesafe_key")
    @classmethod
    def validate_secrets(cls, value: str) -> str:
        value = value.strip()
        if any(not 33 <= ord(char) <= 126 for char in value):
            raise ValueError("Credentials must contain printable ASCII without spaces.")
        return value

    @property
    def key(self) -> str:
        return self.openrouter_key if self.provider == "openrouter" else self.typesafe_key

    @property
    def model(self) -> str:
        return PINNED_MODELS[self.provider]

    def limits(self) -> dict:
        return self.model_dump(
            mode="json",
            exclude={"hub_url", "provider", "extension_token", "openrouter_key", "typesafe_key"},
        )

    @classmethod
    def from_environment(cls, ledger: Ledger) -> Settings:
        kwargs = dict(ledger.get("configuration", {}))
        if "HACKATHON_HUB_URL" in os.environ:
            kwargs["hub_url"] = os.environ["HACKATHON_HUB_URL"]
        if "HACKATHON_JEV_PROVIDER" in os.environ:
            kwargs["provider"] = os.environ["HACKATHON_JEV_PROVIDER"]
        return cls(
            **kwargs,
            extension_token=os.environ.get("HACKATHON_EXTENSION_TOKEN", ""),
            openrouter_key=os.environ.get("OPENROUTER_API_KEY", ""),
            typesafe_key=os.environ.get("TYPESAFE_API_KEY", ""),
        )


class BridgeError(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status


def _result(status: str, reason: str, code: str, **fields) -> dict:
    return {"status": status, "reason": reason, "error_code": code, **fields}


def _clean(value, actual_secrets: tuple[str, ...]):
    if isinstance(value, str):
        for secret in actual_secrets:
            if secret:
                value = value.replace(secret, "[redacted]")
        return SAVER_SECRET.sub("[redacted]", redact(value))
    if isinstance(value, list):
        return [_clean(item, actual_secrets) for item in value]
    if isinstance(value, dict):
        return {_clean(key, actual_secrets): _clean(item, actual_secrets) for key, item in value.items()}
    return value


def _seconds_left(job: dict) -> float:
    return (datetime.fromisoformat(job["deadline"]) - datetime.now(UTC)).total_seconds()


def _validate_job(job: dict, project: str, settings: Settings) -> None:
    if (
        not isinstance(job, dict)
        or job.get("project_id") != project
        or job.get("operation") != "jev.decide"
        or job.get("provider", settings.provider) != settings.provider
        or not all(
            isinstance(job.get(k), str) and SAFE_ID.fullmatch(job[k]) for k in ("id", "attempt_id")
        )
        or not isinstance(job.get("evidence_hash"), str)
        or not isinstance(job.get("cache_key"), str)
    ):
        raise BridgeError(502, "Hub returned an invalid or out-of-project job.")
    try:
        _seconds_left(job)
        if job["input"].get("model") not in (None, settings.model):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        raise BridgeError(502, "Hub job deadline or pinned model does not match this pairing.") from None


class Companion:
    def __init__(
        self,
        ledger: Ledger,
        settings: Settings,
        *,
        provider_transport: httpx.AsyncBaseTransport | None = None,
        hub_transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.ledger = ledger
        self.settings = settings
        self.provider_transport = provider_transport
        self.hub_transport = hub_transport
        self.project_id: str | None = None
        self.project_name: str | None = None
        self.device_id: str = ledger.get("device_id") or f"mac-{uuid4().hex}"
        ledger.set("device_id", self.device_id)
        self.connected = False
        self.running = False
        self.paused = False
        self.provider_status = "unchecked" if settings.key else "missing_key"
        self.provider_blocked_until = 0.0
        self.diagnostic = "Enter the extension and provider credentials, then start the bridge."
        self.worker: asyncio.Task | None = None
        self.active: set[asyncio.Task] = set()
        self.in_personal_shutdown = False
        self.wake = asyncio.Event()
        self.content_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    def configure(self, settings: Settings) -> None:
        if self.running or self.active:
            raise BridgeError(
                409, "Stop the bridge and allow active decisions to settle before reconfiguring."
            )
        self.settings = settings
        self.connected = False
        self.project_id = None
        self.project_name = None
        self.provider_status = "unchecked" if settings.key else "missing_key"
        self.provider_blocked_until = 0.0
        self.ledger.set("configuration", settings.model_dump(mode="json"))
        self.wake.set()

    def start(self) -> None:
        if not self.settings.extension_token:
            raise BridgeError(422, "Enter a project extension credential before starting.")
        if not self.settings.key:
            raise BridgeError(422, "Enter the selected provider credential before starting.")
        self.running = True
        self.paused = False
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self._run())
        self.wake.set()

    def stop(self) -> None:
        self.running = False
        self.paused = False
        self.wake.set()

    def set_paused(self, paused: bool) -> None:
        if not self.running:
            raise BridgeError(409, "Start the bridge before pausing or resuming.")
        self.paused = paused
        self.wake.set()

    async def shutdown(self) -> None:
        self.stop()
        self.in_personal_shutdown = True
        self.wake.set()
        if self.worker:
            try:
                await asyncio.wait_for(asyncio.shield(self.worker), timeout=10)
            except TimeoutError:
                self.worker.cancel()
                with suppress(asyncio.CancelledError):
                    await self.worker
        self.ledger.recover()

    async def check_provider(self) -> None:
        settings = self.settings
        if not settings.key:
            self.provider_status = "missing_key"
            raise BridgeError(422, "Enter a key for the selected provider.")
        async with httpx.AsyncClient(transport=self.provider_transport, trust_env=False) as http:
            try:
                await Jev(http, settings.provider, settings.key).check()
            except ProviderError as error:
                if settings is not self.settings:
                    raise BridgeError(
                        409, "The selected credential changed before the check completed."
                    ) from None
                self.provider_status = error.code
                self.diagnostic = error.reason
                raise BridgeError(422, error.reason) from None
        if settings is not self.settings:
            raise BridgeError(409, "The selected credential changed before the check completed.")
        cooling = asyncio.get_running_loop().time() < self.provider_blocked_until
        self.provider_status = "rate_limited" if cooling else "ready"
        self.diagnostic = (
            "Credential check passed. Waiting for provider cooldown."
            if cooling
            else "Credential check passed without running inference."
        )
        self.wake.set()

    def _provider_ready(self) -> bool:
        return (
            bool(self.settings.key)
            and self.provider_status not in BLOCKING_PROVIDER_STATES
            and asyncio.get_running_loop().time() >= self.provider_blocked_until
        )

    def status(self) -> dict:
        return {
            "running": self.running,
            "paused": self.paused,
            "hub_url": self.settings.hub_url,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "hub_connected": self.connected,
            "provider_status": self.provider_status,
            "provider_configured": bool(self.settings.key),
            "extension_configured": bool(self.settings.extension_token),
            "provider": self.settings.provider,
            "model": self.settings.model,
            "limits": self.settings.limits(),
            "usage": self.ledger.usage(),
            "jobs": self.ledger.jobs(self.settings.hub_url, self.project_id) if self.project_id else [],
            "diagnostic": self.diagnostic,
        }

    async def request(self, client: httpx.AsyncClient, method: str, endpoint: str, **kwargs) -> dict:
        settings = self.settings
        try:
            response = await client.request(
                method,
                settings.hub_url + "/api/extensions/v1" + endpoint,
                headers={"Authorization": f"Bearer {settings.extension_token}"},
                timeout=6,
                follow_redirects=False,
                **kwargs,
            )
        except httpx.HTTPError:
            raise BridgeError(503, "Could not reach the Hub extension bridge.") from None
        if settings is not self.settings:
            raise BridgeError(409, "Pairing settings changed while the request was in flight.")
        if not 200 <= response.status_code < 300:
            if response.status_code in (401, 403):
                raise BridgeError(response.status_code, "The Hub rejected this extension credential.")
            if response.status_code == 404:
                raise BridgeError(404, "The selected Hub does not expose this extension bridge or job.")
            raise BridgeError(
                response.status_code, f"The Hub extension bridge returned HTTP {response.status_code}."
            )
        try:
            data = response.json() if response.content else {}
        except (ValueError, UnicodeError):
            raise BridgeError(502, "The Hub returned an unreadable response.") from None
        if not isinstance(data, dict):
            raise BridgeError(502, "The Hub returned an unexpected document.")
        return data

    async def _register(self, client: httpx.AsyncClient, route: str) -> dict:
        response = await self.request(
            client,
            "POST",
            route,
            json={
                "protocol": "hh-extension/1",
                "device_id": self.device_id,
                "ready": self.running and self._provider_ready(),
                "paused": self.paused or not self.running,
                "provider": self.settings.provider,
                "model": self.settings.model,
                "limits": self.settings.limits(),
                "provider_status": self.provider_status,
            },
        )
        project = response.get("project_id")
        if not isinstance(project, str) or not SAFE_ID.fullmatch(project):
            raise BridgeError(502, "The Hub did not return a valid project pairing.")
        if self.project_id and self.project_id != project:
            raise BridgeError(
                409, "The Hub changed this connection's project scope. Reconfigure before resuming."
            )
        self.project_id = project
        self.project_name = (
            response.get("project_name") if isinstance(response.get("project_name"), str) else None
        )
        return response

    async def _read_events(self, client: httpx.AsyncClient, project: str) -> None:
        hub = self.settings.hub_url
        after = self.ledger.get(f"cursor:{hub}:{project}", 0)
        batch = await self.request(client, "GET", "/events", params={"after": after})
        cursor = batch.get("cursor")
        events = batch.get("events")
        if (
            not isinstance(cursor, int)
            or cursor < after
            or not isinstance(events, list)
            or len(events) > 256
            or any(
                not isinstance(e, dict)
                or not isinstance(e.get("id"), int)
                or not after < e["id"] <= cursor
                or not isinstance(e.get("kind"), str)
                for e in events
            )
        ):
            raise BridgeError(502, "The Hub returned an invalid event batch.")
        if cursor != after:
            self.ledger.events(hub, project, events, cursor)

    async def _flush(self, client: httpx.AsyncClient, project: str) -> None:
        hub = self.settings.hub_url
        for job, result in self.ledger.pending(hub, project):
            try:
                receipt = await self.request(
                    client,
                    "POST",
                    f"/jobs/{job['id']}/result",
                    json={
                        "device_id": self.device_id,
                        "attempt_id": job["attempt_id"],
                        "result": result,
                    },
                )
            except BridgeError as error:
                if error.status not in (404, 409, 410):
                    raise
                self.ledger.phase(hub, job, "superseded")
            else:
                self.ledger.phase(
                    hub, job, "result_delivered" if receipt.get("current") else "superseded"
                )

    async def _run(self) -> None:
        last_heartbeat = 0.0
        registered = False
        enabled = False
        backoff = POLL_SECONDS
        loop = asyncio.get_running_loop()
        async with (
            httpx.AsyncClient(transport=self.hub_transport, trust_env=False) as client,
            httpx.AsyncClient(transport=self.provider_transport, trust_env=False) as provider_client,
        ):
            try:
                while True:
                    self.wake.clear()
                    if self.in_personal_shutdown and not self.active:
                        if registered and self.project_id:
                            with suppress(BridgeError):
                                await self._flush(client, self.project_id)
                                await self._register(client, "/heartbeat")
                        break
                    try:
                        if self.running or self.active or self.connected:
                            if (
                                not registered
                                or self.project_id is None
                                or loop.time() - last_heartbeat >= HEARTBEAT_SECONDS
                            ):
                                reply = await self._register(
                                    client,
                                    "/heartbeat" if registered and self.project_id else "/register",
                                )
                                last_heartbeat = loop.time()
                                self.connected = registered = True
                                enabled = bool(reply.get("enabled"))
                                if self.provider_status in ("unchecked", "ready"):
                                    self.diagnostic = (
                                        "Connected to the selected project."
                                        if enabled
                                        else "Saver is disabled in the Hub."
                                    )
                            project = self.project_id
                            if project:
                                await self._flush(client, project)
                                if (
                                    self.running
                                    and enabled
                                    and not self.paused
                                    and self._provider_ready()
                                ):
                                    await self._read_events(client, project)
                                    for _ in range(self.settings.parallel_requests - len(self.active)):
                                        batch = await self.request(
                                            client,
                                            "POST",
                                            "/jobs/claim",
                                            json={"device_id": self.device_id},
                                        )
                                        job = batch.get("job")
                                        if job is None:
                                            break
                                        _validate_job(job, project, self.settings)
                                        if not self.ledger.received(self.settings.hub_url, job):
                                            break
                                        task = asyncio.create_task(
                                            self._process(client, provider_client, job)
                                        )
                                        self.active.add(task)
                                        task.add_done_callback(self._finish_task)
                            if registered and not self.running and not self.active:
                                await self._register(client, "/heartbeat")
                                self.connected = registered = False
                            backoff = POLL_SECONDS
                        delay = backoff if self.running or self.active else HEARTBEAT_SECONDS
                    except (BridgeError, sqlite3.Error) as error:
                        self.diagnostic = (
                            str(error)
                            if isinstance(error, BridgeError)
                            else "Companion storage is unavailable."
                        )
                        self.connected = registered = False
                        delay = min(backoff * 2, 30)
                        backoff = delay
                    try:
                        await asyncio.wait_for(self.wake.wait(), timeout=delay)
                    except TimeoutError:
                        pass
            finally:
                self.connected = False
                for task in self.active:
                    task.cancel()
                if self.active:
                    await asyncio.gather(*self.active, return_exceptions=True)

    def _finish_task(self, task: asyncio.Task) -> None:
        self.active.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.diagnostic = (
                "The companion could not complete a job. Its durable state is available for recovery."
            )
        self.wake.set()

    async def _renew(self, client: httpx.AsyncClient, job: dict, lease_lost: asyncio.Event) -> None:
        while True:
            await asyncio.sleep(LEASE_RENEW_SECONDS)
            try:
                receipt = await self.request(
                    client,
                    "POST",
                    f"/jobs/{job['id']}/renew",
                    json={"device_id": self.device_id, "attempt_id": job["attempt_id"]},
                )
                if receipt.get("current") is not True:
                    lease_lost.set()
                    return
            except BridgeError as error:
                if error.status in (401, 403, 404, 409, 410):
                    lease_lost.set()
                    return

    async def _process(
        self, client: httpx.AsyncClient, provider_client: httpx.AsyncClient, job: dict
    ) -> None:
        settings = self.settings
        hub = settings.hub_url
        lost = asyncio.Event()
        renewal = asyncio.create_task(self._renew(client, job, lost))
        key = None
        lock = None
        try:
            from ..jev_contract import DecisionInput

            supplied = DecisionInput.model_validate(job["input"]).model_dump(exclude_none=True)
            payload = _clean(supplied, (settings.key, settings.extension_token))
            validated = DecisionInput.model_validate(payload).model_dump(exclude_none=True)
            state = validated["state"]
            questions = validated["questions"]
            if validated != supplied:
                self.ledger.phase(
                    hub,
                    job,
                    "result_stored",
                    _result(
                        "abstain",
                        "Evidence filters matched sensitive text. Review before sending.",
                        "filtered_question",
                    ),
                )
                return
            if not state.strip():
                self.ledger.phase(
                    hub,
                    job,
                    "result_stored",
                    _result("abstain", "No authorized evidence was supplied.", "missing_evidence"),
                )
                return
            body = payload_bytes(settings.provider, state, questions)
            key = cache_key(hub, job, settings.provider, body)
            lock, count = self.content_locks.get(key, (asyncio.Lock(), 0))
            self.content_locks[key] = lock, count + 1
            async with lock:
                cached = self.ledger.cached(key)
                if lost.is_set() or _seconds_left(job) <= 0.5:
                    self.ledger.phase(
                        hub,
                        job,
                        "result_stored",
                        _result(
                            "unavailable", "The claim expired before contacting Jev.", "claim_expired"
                        ),
                    )
                elif cached is not None:
                    self.ledger.phase(
                        hub,
                        job,
                        "result_stored",
                        {
                            **cached,
                            "provider": settings.provider,
                            "cache_hit": True,
                            "provider_request": False,
                            "request_count": 0,
                            "retry_count": 0,
                            "latency_ms": 0,
                        },
                    )
                else:
                    await self._decide(client, provider_client, job, key, body, questions, lost)
        except (KeyError, TypeError, ValueError, ValidationError, ProviderError) as error:
            reason = (
                error.reason
                if isinstance(error, ProviderError)
                else "The Hub job has incomplete or invalid evidence."
            )
            self.ledger.phase(hub, job, "result_stored", _result("abstain", reason, "invalid_evidence"))
        finally:
            renewal.cancel()
            with suppress(asyncio.CancelledError):
                await renewal
            if key is not None and lock is not None:
                _, users = self.content_locks[key]
                if users == 1:
                    del self.content_locks[key]
                else:
                    self.content_locks[key] = lock, users - 1

    async def _decide(
        self,
        client: httpx.AsyncClient,
        provider_client: httpx.AsyncClient,
        job: dict,
        key: str,
        body: bytes,
        questions: dict,
        lost: asyncio.Event,
    ) -> None:
        settings = self.settings
        hub = settings.hub_url
        provider = settings.provider
        api = Jev(provider_client, provider, settings.key)
        started = monotonic()
        for retry in range(2):
            metadata = {
                "provider": provider,
                "pricing_date": settings.pricing_date.isoformat(),
                "retry_count": 0,
                "request_count": retry,
                "provider_request": bool(retry),
            }
            if not self._provider_ready() or self.paused or (retry and not self.running):
                self.ledger.phase(
                    hub,
                    job,
                    "result_stored",
                    _result(
                        "unavailable",
                        "The provider is unavailable or the companion paused.",
                        "provider_paused",
                        **metadata,
                    ),
                )
                return
            reservation, limit = self.ledger.reserve(
                hub,
                job,
                provider,
                reservation_for(body, settings.input_usd_per_million),
                settings.limits(),
            )
            if reservation is None:
                metadata["latency_ms"] = round((monotonic() - started) * 1_000)
                self.ledger.phase(
                    hub, job, "result_stored", _result("unavailable", limit, "budget_limit", **metadata)
                )
                return
            try:
                if lost.is_set() or _seconds_left(job) <= 0.5:
                    raise BridgeError(409, "The claim expired before contacting Jev.")
                receipt = await self.request(
                    client,
                    "POST",
                    f"/jobs/{job['id']}/requested",
                    json={"device_id": self.device_id, "attempt_id": job["attempt_id"]},
                )
                if (
                    receipt.get("current") is not True
                    or lost.is_set()
                    or _seconds_left(job) <= 0.5
                    or not self._provider_ready()
                    or self.paused
                    or (retry and not self.running)
                ):
                    raise BridgeError(409, "The claim expired before contacting Jev.")
            except BridgeError as error:
                metadata["latency_ms"] = round((monotonic() - started) * 1_000)
                self.ledger.finish(
                    hub,
                    job,
                    _result("unavailable", str(error), "claim_lost", **metadata),
                    reservation,
                    "void",
                )
                return
            self.ledger.phase(hub, job, "provider_requested")
            self.ledger.record(reservation, "sent")
            metadata.update(
                provider_request=True, request_count=retry + 1, retry_count=retry, cache_hit=False
            )
            timeout = min(12.0, max(0.1, _seconds_left(job)))
            try:
                async with asyncio.timeout(timeout):
                    result = await api.decide(
                        body, questions, settings.input_usd_per_million, timeout=timeout
                    )
            except TimeoutError:
                error = ProviderError(
                    "timeout", "The decision timed out. Billing may still occur.", uncertain=True
                )
            except ProviderError as provider_error:
                error = provider_error
            else:
                if self._provider_ready():
                    self.provider_status = "ready"
                metadata["latency_ms"] = round((monotonic() - started) * 1_000)
                result.update(metadata)
                self.ledger.finish(hub, job, result, reservation, "settled")
                if (
                    result["status"] == "ok"
                    and result.get("model") == settings.model
                    and not lost.is_set()
                ):
                    self.ledger.cache(key, result)
                return
            retry_after = error.retry_after if error.retry_after is not None else 1.0
            if (
                not retry
                and error.code == "rate_limited"
                and retry_after <= 4
                and _seconds_left(job) > retry_after + 1
                and not lost.is_set()
            ):
                delay = max(0.25, retry_after)
                self.provider_blocked_until = max(
                    self.provider_blocked_until, asyncio.get_running_loop().time() + delay
                )
                self.ledger.record(reservation, "settled")
                await asyncio.sleep(delay)
                continue
            if self.provider_status not in BLOCKING_PROVIDER_STATES:
                self.provider_status = error.code
            if error.code in ("rate_limited", "overloaded", "timeout", "offline"):
                self.provider_blocked_until = max(
                    self.provider_blocked_until, asyncio.get_running_loop().time() + max(retry_after, 5)
                )
            self.diagnostic = error.reason
            metadata["latency_ms"] = round((monotonic() - started) * 1_000)
            result = _result(
                "error" if error.code in ("malformed", "provider_error") else "unavailable",
                error.reason,
                error.code,
                uncertain=error.uncertain,
                **metadata,
            )
            if error.input_tokens is not None and error.output_tokens is not None:
                result["usage"] = {
                    "input_tokens": error.input_tokens,
                    "output_tokens": error.output_tokens,
                    "estimated_usd": error.input_tokens * settings.input_usd_per_million / 1_000_000,
                }
                if error.reported_usd is not None:
                    result["usage"]["provider_reported_usd"] = error.reported_usd
            self.ledger.finish(
                hub, job, result, reservation, "uncertain" if error.uncertain else "settled"
            )
            return
