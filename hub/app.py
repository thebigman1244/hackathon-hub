import asyncio
import json
import logging
import sqlite3
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

import anyio
from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from .activity import Activity, ActivityCredential, ActivityReport
from .coordination import Coordination, project_scope
from .dispatch import Dispatch
from .distribution import DistributionPreview, DistributionSubmit, preview, submit
from .hosting import AccessPaths, current_mcp
from .mcp_activity import record_mcp_contact
from .mcp_server import build_mcp, request_actor
from .models import (
    Acknowledgment,
    AgentUpdate,
    Control,
    CredentialCreate,
    DecisionCreate,
    Device,
    Heartbeat,
    Identifier,
    Login,
    MessageCreate,
    ProjectCreate,
    ProjectUpdate,
    RunUpdate,
    TaskCreate,
    TaskUpdate,
)
from .saver import CompanionDevice, CompanionUpdate, JobAttempt, JobResult, Saver, SaverSettings
from .store import Actor, HubError, Store, after, authenticate, cursor, issue, now

SESSION = "hackathon_session"
SESSION_HOURS = 12
MAX_REQUEST_BYTES = 256 * 1024
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Config:
    db_path: Path
    public_url: str = "http://127.0.0.1:8000"
    frontend: Path = Path("frontend/dist")
    demo: bool = False
    turns_per_hour: int = 8
    development: bool = False
    extra_hosts: tuple[str, ...] = ()
    cloudflare_url: str = ""
    zerotier_url: str = ""
    lan_url: str = ""


class RateLimit:
    def __init__(self):
        self._requests: dict[str, deque[float]] = {}
        self._lock = Lock()
        self._cleaned = monotonic()

    def check(self, key: str, threshold: int) -> None:
        with self._lock:
            instant = monotonic()
            cutoff = instant - 60
            if self._cleaned < cutoff:
                self._requests = {
                    key: values for key, values in self._requests.items() if values[-1] > cutoff
                }
                self._cleaned = instant
            values = self._requests.setdefault(key, deque())
            while values and values[0] <= cutoff:
                values.popleft()
            if len(values) >= threshold:
                raise HubError(429, "Too many requests. Try again in a minute")
            values.append(instant)


def error(status: int, message: str) -> JSONResponse:
    headers = {"Retry-After": "60"} if status == 429 else {}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse({"detail": message}, status_code=status, headers=headers)


def bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class LimitRequestBody:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}:
            await self.app(scope, receive, send)
            return

        content_length = Request(scope).headers.get("content-length")
        if content_length is not None:
            if not content_length.isascii() or not content_length.isdecimal():
                await error(400, "Invalid Content-Length")(scope, receive, send)
                return
            if len(content_length) > 10 or int(content_length) > MAX_REQUEST_BYTES:
                await error(413, "Request body is too large")(scope, receive, send)
                return

        body = bytearray()
        while True:
            chunk = await receive()
            if chunk["type"] == "http.disconnect":
                return
            if len(body) + len(chunk.get("body", b"")) > MAX_REQUEST_BYTES:
                await error(413, "Request body is too large")(scope, receive, send)
                return
            body.extend(chunk.get("body", b""))
            if not chunk.get("more_body", False):
                break

        buffered = True

        async def replay_body():
            nonlocal buffered
            if not buffered:
                return await receive()
            buffered = False
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay_body, send)


def create_app(config: Config) -> FastAPI:
    from . import (
        capacity,
        contracts,
        event,
        files,
        library,
        metrics,
        onboarding,
        reviews,
        skills,
        vault,
        venice,
    )

    public = urlsplit(config.public_url)
    if (
        public.scheme not in {"http", "https"}
        or not public.hostname
        or public.username
        or public.password
        or public.path not in ("", "/")
        or public.query
        or public.fragment
    ):
        raise ValueError("HACKATHON_PUBLIC_URL must be an HTTP(S) origin without credentials or a path")
    if public.scheme == "http" and public.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
        "testserver",
    }:
        raise ValueError("Use an HTTPS public URL for remote coordination")

    if config.db_path.resolve().is_relative_to((config.frontend / "assets").resolve()):
        raise ValueError("Keep private coordinator storage outside dashboard assets")
    store = Store(config.db_path)
    service = Coordination(store, demo=config.demo)
    saver = Saver(store)
    activity = Activity(store)
    dispatch = Dispatch(store, config.demo, config.turns_per_hour)
    limits = RateLimit()
    hosts = [public.hostname, "127.0.0.1", "localhost", *config.extra_hosts]
    mcp_hosts = [public.netloc, "127.0.0.1:*", "localhost:*", *config.extra_hosts]
    paths = AccessPaths(config)
    origins = list(paths.origins.values())
    for authority, origin_url in paths.origins.items():
        if authority != public.netloc.lower():
            hosts.append(urlsplit(origin_url).hostname)
            mcp_hosts.append(authority)
    if config.development or public.scheme == "http":
        origins += ["http://localhost:5173", "http://127.0.0.1:5173"]
        if public.port:
            origins += [f"http://localhost:{public.port}", f"http://127.0.0.1:{public.port}"]
    mcp_url = config.public_url.rstrip("/") + "/mcp"
    mcp = build_mcp(service, mcp_hosts, origins, saver, mcp_url)
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.initialize(demo=config.demo)
        async with mcp.session_manager.run(), vault.export_worker(store):
            yield

    app = FastAPI(
        title="Hackathon Hub", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.store = store
    app.state.service = service
    app.state.saver = saver

    app.add_middleware(LimitRequestBody)

    @app.middleware("http")
    async def secure_request(request: Request, call_next):
        started = monotonic()
        origin = request.headers.get("origin")
        dashboard_link = (
            request.method == "GET"
            and request.url.path == "/"
            and request.headers.get("sec-fetch-mode") == "navigate"
            and request.headers.get("sec-fetch-dest") == "document"
        )
        if (origin is not None and origin not in origins) or (
            request.headers.get("sec-fetch-site") == "cross-site" and not dashboard_link
        ):
            return error(403, "Origin is not allowed")
        host = request.headers.get("host", "").lower()
        if any(paths.paths.values()):
            expected_origin = paths.origins.get(host)
            local_companion = (
                request.url.hostname in {"127.0.0.1", "localhost"}
                and request.url.path.startswith("/api/extensions/v1/")
                and origin is None
            )
            if expected_origin is None and request.url.path != "/api/health" and not local_companion:
                return error(403, "Unknown Hub route")
            if origin and origin != expected_origin:
                return error(403, "Origin does not match this Hub route")
        token = paths.begin(host)
        try:
            response = await call_next(request)
        finally:
            paths.end(token)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
            "object-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
        )
        if request.url.path.startswith(("/api", "/mcp")):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Server-Timing"] = f"hub;dur={(monotonic() - started) * 1_000:.2f}"
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    @app.exception_handler(HubError)
    async def handle_error(_request: Request, exc: HubError):
        return error(exc.status, str(exc))

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/setup"):
            return error(422, "Invalid setup details. Check the device settings and helper version.")
        if request.url.path.startswith("/api/venice"):
            return error(
                422,
                "Invalid Venice configuration or input. Check the selected model, limits and fields.",
            )
        if request.url.path == "/api/activity/report":
            return error(422, "Activity report is not valid")
        problems = [
            {"loc": item["loc"], "msg": item["msg"], "type": item["type"]} for item in exc.errors()
        ]
        return JSONResponse({"detail": problems}, status_code=422)

    @app.exception_handler(sqlite3.Error)
    async def handle_db_error(_request: Request, _exc: sqlite3.Error):
        return error(503, "Database operation unavailable. Check readiness and persistent storage")

    def authorized(token: str, role: str) -> Actor:
        with store.read() as db:
            return authenticate(db, token, role)

    def human(request: Request) -> Actor:
        actor = authorized(request.cookies.get(SESSION, ""), "session")
        expected = request.headers.get("X-Hub-Actor")
        if request.method != "GET" and request.url.path.startswith("/api/setup") and not expected:
            raise HubError(409, "Confirm the signed-in account before changing setup")
        if expected is not None and expected != actor.id:
            raise HubError(409, "Account changed. Reload and confirm your identity before continuing")
        if request.url.path.startswith("/api/venice") and not expected:
            raise HubError(409, "Confirm the signed-in account before accessing Venice")
        limits.check(f"human:{actor.id}", 240)
        paths.observe()
        return actor

    def runner(request: Request) -> Actor:
        actor = authorized(bearer(request), "runner")
        limits.check(f"runner:{actor.project_id}:{actor.id}", 240)
        return actor

    def extension(request: Request) -> Actor:
        actor = authorized(bearer(request), "extension")
        limits.check(f"extension:{actor.credential_id}", 240)
        return actor

    for feature in (capacity, contracts, event, library, files, reviews, vault, venice, skills, metrics):
        feature.register_http(app, store, human)

    onboarding.register_http(app, store, human, mcp_url, mcp, limits)

    @app.get("/api/health")
    def health():
        ready = store.ready()
        return JSONResponse(
            {"server": "ready", "database": "ready" if ready else "unavailable", "demo": config.demo},
            status_code=200 if ready else 503,
        )

    @app.post("/api/login")
    def login(request: Request, body: Login):
        limits.check(f"login:{request.client.host if request.client else 'unknown'}", 12)
        with store.transaction() as db:
            actor = authenticate(db, body.token, "human")
            duration = timedelta(hours=SESSION_HOURS)
            session = issue(db, "session", actor.id, None, after(duration), actor.credential_id)
        response = JSONResponse(actor.label())
        response.set_cookie(
            SESSION,
            session,
            max_age=int(duration.total_seconds()),
            secure=public.scheme == "https",
            httponly=True,
            samesite="strict",
        )
        return response

    @app.post("/api/logout")
    def logout(request: Request):
        token = request.cookies.get(SESSION, "")
        try:
            with store.transaction() as db:
                actor = authenticate(db, token, "session")
                db.execute(
                    "UPDATE credentials SET revoked_at = ? WHERE id = ?", (now(), actor.credential_id)
                )
        except HubError as exc:
            if exc.status != 401:
                raise
        response = JSONResponse({"signed_out": True})
        response.delete_cookie(
            SESSION, secure=public.scheme == "https", httponly=True, samesite="strict"
        )
        return response

    @app.get("/api/hosting")
    def hosting(actor: Annotated[Actor, Depends(human)]):
        return paths.report(store)

    @app.get("/api/state")
    def state(actor: Annotated[Actor, Depends(human)], project: Identifier | None = None):
        return {**service.state(actor, project), "mcp_url": current_mcp(mcp_url)}

    @app.post("/api/distribution/preview")
    def distribution_preview(
        body: DistributionPreview, actor: Annotated[Actor, Depends(human)], project: Identifier
    ):
        return preview(store, actor, project, body)

    @app.post("/api/distribution", status_code=201)
    def distribute(
        body: DistributionSubmit, actor: Annotated[Actor, Depends(human)], project: Identifier
    ):
        limits.check(f"distribution:{actor.id}:{project}", 30)
        return submit(store, actor, project, body)

    @app.post("/api/projects", status_code=201)
    def add_project(body: ProjectCreate, actor: Annotated[Actor, Depends(human)]):
        return service.add_project(actor, body)

    @app.post("/api/credentials", status_code=201)
    def add_credential(
        body: CredentialCreate, actor: Annotated[Actor, Depends(human)], project: Identifier
    ):
        limits.check(f"issue:{actor.id}", 12)
        origin = current_mcp(mcp_url).removesuffix("/mcp")
        return {
            **service.issue_project_credential(actor, project, body),
            "public_url": origin,
            "mcp_url": f"{origin}/mcp",
        }

    @app.patch("/api/project")
    def update_project(
        body: ProjectUpdate, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return service.update_project(actor, project, body)

    @app.get("/api/activity")
    def activity_dashboard(actor: Annotated[Actor, Depends(human)], project: Identifier | None = None):
        return activity.dashboard(actor, project)

    @app.get("/api/activity/launcher")
    def activity_launcher(_actor: Annotated[Actor, Depends(human)]):
        script = Path(__file__).with_name("activity_client.py")
        if not script.is_file():
            raise HubError(503, "Activity launcher is unavailable")
        return FileResponse(script, filename=script.name, media_type="application/octet-stream")

    @app.post("/api/activity/credential", status_code=201)
    def activity_issue(
        body: ActivityCredential, actor: Annotated[Actor, Depends(human)], project: Identifier
    ):
        limits.check(f"activity-credential:{actor.id}", 12)
        return activity.issue(actor, project, body.agent_id)

    @app.delete("/api/activity/credential")
    def activity_revoke(
        body: ActivityCredential, actor: Annotated[Actor, Depends(human)], project: Identifier
    ):
        return activity.revoke(actor, project, body.agent_id)

    def reporter(request: Request) -> str:
        token = bearer(request)
        actor = activity.authenticate(token)
        limits.check(f"activity-report:{actor.project_id}:{actor.id}", 240)
        return token

    @app.post("/api/activity/report")
    def activity_report(body: ActivityReport, token: Annotated[str, Depends(reporter)]):
        return activity.report(token, body)

    @app.get("/api/saver")
    def saver_dashboard(actor: Annotated[Actor, Depends(human)], project: Identifier | None = None):
        return saver.status(actor, project, dashboard=True)

    @app.patch("/api/saver")
    def saver_configure(
        body: SaverSettings, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return saver.configure(actor, project, body)

    @app.post("/api/saver/jobs/{job_id}/cancel")
    def saver_cancel(
        job_id: Identifier, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return saver.control(actor, project, job_id, retry=False)

    @app.post("/api/saver/jobs/{job_id}/retry")
    def saver_retry(
        job_id: Identifier, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return saver.control(actor, project, job_id, retry=True)

    @app.post("/api/extensions/v1/register")
    @app.post("/api/extensions/v1/heartbeat")
    def extension_register(body: CompanionUpdate, actor: Annotated[Actor, Depends(extension)]):
        return saver.register(actor, body)

    @app.get("/api/extensions/v1/events")
    def extension_events(
        actor: Annotated[Actor, Depends(extension)], after: Annotated[int, Query(ge=0)] = 0
    ):
        return saver.events(actor, after)

    @app.post("/api/extensions/v1/jobs/claim")
    def extension_claim(body: CompanionDevice, actor: Annotated[Actor, Depends(extension)]):
        return saver.claim(actor, body.device_id)

    @app.post("/api/extensions/v1/jobs/{job_id}/requested")
    def extension_requested(
        job_id: Identifier, body: JobAttempt, actor: Annotated[Actor, Depends(extension)]
    ):
        return saver.attempt_transition(actor, job_id, body, provider_requested=True)

    @app.post("/api/extensions/v1/jobs/{job_id}/renew")
    def extension_renew(
        job_id: Identifier, body: JobAttempt, actor: Annotated[Actor, Depends(extension)]
    ):
        return saver.attempt_transition(actor, job_id, body, provider_requested=False)

    @app.post("/api/extensions/v1/jobs/{job_id}/result")
    def extension_result(
        job_id: Identifier, body: JobResult, actor: Annotated[Actor, Depends(extension)]
    ):
        return saver.report(actor, job_id, body)

    @app.post("/api/tasks", status_code=201)
    def add_task(
        body: TaskCreate, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return service.add_task(actor, project, body)

    @app.patch("/api/tasks/{task_id}")
    def update_task(
        task_id: Identifier,
        body: TaskUpdate,
        actor: Annotated[Actor, Depends(human)],
        project: Identifier | None = None,
    ):
        return service.update_task(actor, project, task_id, body)

    @app.post("/api/messages", status_code=201)
    def send_message(
        body: MessageCreate, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return service.send(actor, project, body)

    @app.post("/api/messages/{message_id}/ack")
    def acknowledge(
        message_id: Identifier,
        actor: Annotated[Actor, Depends(human)],
        body: Acknowledgment | None = None,
        project: Identifier | None = None,
    ):
        return service.ack(actor, project, message_id, body.acted if body else False)

    @app.post("/api/decisions", status_code=201)
    def record_decision(
        body: DecisionCreate, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return service.decision(actor, project, body)

    @app.patch("/api/agents/{agent_id}")
    def update_agent(
        agent_id: Identifier,
        body: AgentUpdate,
        actor: Annotated[Actor, Depends(human)],
        project: Identifier | None = None,
    ):
        return service.update_agent(actor, project, agent_id, body)

    @app.post("/api/controls")
    def controls(
        body: Control, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return service.control(actor, project, body.agent_id, body.action)

    @app.post("/api/runner/heartbeat")
    def heartbeat(body: Heartbeat, actor: Annotated[Actor, Depends(runner)]):
        return dispatch.heartbeat(actor, body)

    @app.post("/api/runner/disconnect")
    def disconnect(body: Device, actor: Annotated[Actor, Depends(runner)]):
        return dispatch.disconnect(actor, body.device)

    @app.post("/api/runner/claim")
    def claim(body: Device, actor: Annotated[Actor, Depends(runner)]):
        return dispatch.claim(actor, body.device)

    @app.patch("/api/runner/runs/{run_id}")
    def report(run_id: Identifier, body: RunUpdate, actor: Annotated[Actor, Depends(runner)]):
        return dispatch.report(actor, run_id, body)

    def event_snapshot(token: str, role: str, project: str | None) -> int:
        with store.read() as db:
            actor = authenticate(db, token, role)
            return cursor(db, project_scope(db, actor, project))

    def event_response(request: Request, token: str, role: str, project: str | None):
        header = request.headers.get("last-event-id", "")
        requested = int(header) if header.isascii() and header.isdecimal() and len(header) < 19 else -1
        initial = event_snapshot(token, role, project)

        async def stream():
            last = min(requested, initial)
            wake = asyncio.Event()
            loop = asyncio.get_running_loop()

            def notify():
                if not loop.is_closed():
                    loop.call_soon_threadsafe(wake.set)

            snapshot = partial(event_snapshot, token, role, project)
            refresh_at = monotonic() + 15
            with store.listen(notify):
                while True:
                    wake.clear()
                    try:
                        current = await anyio.to_thread.run_sync(snapshot)
                    except HubError:
                        yield 'event: authentication\ndata: {"expired":true}\n\n'
                        return
                    if current != last or monotonic() >= refresh_at:
                        last = current
                        refresh_at = monotonic() + 15
                        yield f"id: {current}\ndata: {json.dumps({'cursor': current})}\n\n"
                    try:
                        await asyncio.wait_for(wake.wait(), timeout=max(0.1, refresh_at - monotonic()))
                    except TimeoutError:
                        if role == "runner":
                            yield ": keepalive\n\n"

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    @app.get("/api/events")
    def human_events(
        request: Request, actor: Annotated[Actor, Depends(human)], project: Identifier | None = None
    ):
        return event_response(request, request.cookies[SESSION], "session", project)

    @app.get("/api/runner/events")
    def runner_events(request: Request, actor: Annotated[Actor, Depends(runner)]):
        return event_response(request, bearer(request), "runner", actor.project_id)

    class AuthenticatedMcp:
        async def __call__(self, scope, receive, send):
            request = Request(scope, receive)
            try:
                actor = await anyio.to_thread.run_sync(authorized, bearer(request), "agent")
                limits.check(f"agent:{actor.project_id}:{actor.id}", 180)
            except HubError as exc:
                await error(exc.status, str(exc))(scope, receive, send)
                return
            context = request_actor.set(actor)

            async def observe_response(message):
                if (
                    request.method == "POST"
                    and message["type"] == "http.response.start"
                    and 200 <= message["status"] < 300
                ):
                    try:
                        await anyio.to_thread.run_sync(record_mcp_contact, store, actor)
                    except (sqlite3.Error, HubError):
                        logger.warning("Could not record MCP contact")
                await send(message)

            try:
                await mcp_app(scope, receive, observe_response)
            finally:
                request_actor.reset(context)

    app.router.routes.append(
        Route("/mcp", endpoint=AuthenticatedMcp(), methods=["GET", "POST", "DELETE"])
    )

    @app.get("/{path:path}", include_in_schema=False)
    def dashboard(path: str):
        if path.startswith(("api/", "mcp/")):
            raise HubError(404, "Endpoint not found")
        front = config.frontend.resolve()
        requested = (front / path).resolve()
        if requested == (front / "companion.html").resolve():
            raise HubError(404, "Asset not found")
        # Serve only the Vite entry page and compiled assets, even on a misconfigured host.
        if (
            requested.is_relative_to(front / "assets")
            and requested.is_file()
            and requested.suffix in {".js", ".css", ".svg", ".png", ".woff2", ".ico"}
        ):
            return FileResponse(requested)
        if path == "index.html":
            path = ""
        if path and ("." in Path(path).name or path.startswith("assets/")):
            raise HubError(404, "Asset not found")
        index = front / "index.html"
        if not index.is_file() or index.is_symlink():
            raise HubError(503, "Dashboard build missing. Run npm ci and npm run build in frontend")
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    return app
