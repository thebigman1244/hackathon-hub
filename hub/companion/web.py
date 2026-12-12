"""Private loopback control surface for the local companion."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.staticfiles import StaticFiles

from .bridge import BridgeError, Companion, Settings

CONTROL_COOKIE = "hhub_saver_local"
VERSION_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:[-+][a-zA-Z0-9.-]+)?")


def _read_record(path: Path) -> dict:
    try:
        value = json.loads(path.read_text()) if path.stat().st_size <= 512_000 else {}
    except (OSError, UnicodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _version(record: dict) -> str | None:
    value = record.get("version")
    return (
        value if isinstance(value, str) and len(value) <= 40 and VERSION_TEXT.fullmatch(value) else None
    )


def ponytail_presence() -> dict:
    """Observe local installation records while leaving session activation unverified."""
    home = Path.home()
    codex_plugins = home / ".codex" / "plugins" / "cache"
    codex_records = [
        record
        for path in codex_plugins.glob("*/ponytail/*/.codex-plugin/plugin.json")
        if (record := _read_record(path)).get("name") == "ponytail"
    ]
    installed = home / ".claude" / "plugins" / "installed_plugins.json"
    entries = _read_record(installed).get("plugins", {})
    claude_records = (
        [
            value
            for key, records in entries.items()
            if key.split("@", 1)[0] == "ponytail" and isinstance(records, list)
            for value in records
            if isinstance(value, dict)
        ]
        if isinstance(entries, dict)
        else []
    )
    return {
        client: {
            "installed": bool(records),
            "effective": None,
            "version": next((version for record in records if (version := _version(record))), None),
            "details": (
                "Local plugin files found. Verify activation in the native session."
                if records
                else "No plugin installation found in the standard local records."
            ),
        }
        for client, records in (("codex", codex_records), ("claude", claude_records))
    }


class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")


class ControlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start", "stop", "pause", "resume", "quit"]


def create_local(
    companion: Companion,
    frontend: Path,
    port: int,
    access: str,
    *,
    start: bool = False,
    on_quit: Callable[[], None] | None = None,
) -> FastAPI:
    origin = f"http://127.0.0.1:{port}"
    local_session = secrets.token_urlsafe(32)
    attempts: list[float] = []
    presence = ponytail_presence()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        companion.ledger.recover()
        companion.ledger.remove_old_records()
        if start:
            companion.start()
        try:
            yield
        finally:
            await companion.shutdown()

    app = FastAPI(
        title="Hackathon Hub Companion",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    assets = frontend / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.middleware("http")
    async def protect_local(request: Request, call_next):
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Open the local panel directly."}, status_code=403)
        if request.method not in ("GET", "HEAD"):
            if request.headers.get("origin") != origin:
                return JSONResponse(
                    {"detail": "The request must originate from the local panel."}, status_code=403
                )
            if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
                return JSONResponse(
                    {"detail": "Use the local panel to submit settings."}, status_code=415
                )
            size = request.headers.get("content-length")
            if size is None or not size.isdigit() or int(size) > 16_384:
                return JSONResponse(
                    {"detail": "The local request exceeded its size limit."}, status_code=413
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'; "
            "base-uri 'none'; object-src 'none'; style-src 'self'; connect-src 'self'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def request_validation(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "Some local settings have an invalid format."}, status_code=422)

    @app.exception_handler(BridgeError)
    async def bridge_failure(_request: Request, error: BridgeError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    def authorized(request: Request) -> None:
        cookie = request.cookies.get(CONTROL_COOKIE, "")
        if not cookie.isascii() or not secrets.compare_digest(cookie, local_session):
            raise HTTPException(
                401, "Unlock the local companion with the code shown in its Terminal window."
            )

    def status() -> dict:
        return {**companion.status(), "pony_tail": presence, "can_quit": on_quit is not None}

    @app.get("/", response_class=HTMLResponse)
    async def panel():
        page = frontend / "companion.html"
        if not page.is_file():
            return HTMLResponse(
                "<title>Hackathon Hub Companion</title><h1>Build the local panel</h1>"
                "<p>Run npm --prefix frontend ci and npm --prefix frontend run build, then restart.</p>",
                status_code=503,
            )
        return FileResponse(page, media_type="text/html")

    @app.post("/api/local/session", status_code=204)
    async def authenticate(body: SessionInput, response: Response):
        current = monotonic()
        attempts[:] = [start for start in attempts if current - start < 30]
        if len(attempts) >= 10:
            raise HTTPException(429, "Too many unlock attempts. Try again in 30 seconds.")
        if not secrets.compare_digest(body.access, access):
            attempts.append(current)
            raise HTTPException(401, "The local unlock code is incorrect.")
        attempts.clear()
        response.set_cookie(CONTROL_COOKIE, local_session, httponly=True, samesite="strict", path="/")

    @app.get("/api/local/status", dependencies=[Depends(authorized)])
    async def status_get():
        return status()

    @app.post("/api/local/configure", dependencies=[Depends(authorized)])
    async def configure(patch: dict):
        previous = companion.settings
        merged = {name: getattr(previous, name) for name in Settings.model_fields}
        merged.update(patch)
        try:
            settings = Settings.model_validate(merged)
        except ValidationError as error:
            field = error.errors(include_input=False)[0]["loc"][0]
            if field not in Settings.model_fields:
                field = "setting"
            raise HTTPException(422, f"Invalid companion setting: {field}.") from None
        if settings.hub_url != previous.hub_url and "extension_token" not in patch:
            if previous.extension_token:
                raise HTTPException(422, "Enter an extension credential for the new Hub origin.")
        companion.configure(settings)
        return status()

    @app.post("/api/local/control", dependencies=[Depends(authorized)])
    async def control(body: ControlInput, background: BackgroundTasks):
        match body.action:
            case "start":
                companion.start()
            case "stop":
                companion.stop()
            case "pause":
                companion.set_paused(True)
            case "resume":
                companion.set_paused(False)
            case "quit":
                if on_quit is None:
                    raise HTTPException(409, "Close the companion from the session that launched it.")
                companion.stop()
                background.add_task(on_quit)
        return status()

    @app.post("/api/local/provider-check", dependencies=[Depends(authorized)])
    async def provider_check():
        await companion.check_provider()
        return status()

    @app.post("/api/local/pony-tail", dependencies=[Depends(authorized)])
    async def check_ponytail():
        nonlocal presence
        presence = ponytail_presence()
        return status()

    return app
