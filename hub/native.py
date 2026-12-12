"""The runner's local Codex App Server client."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import inf
from pathlib import Path

BILLING_ENV = frozenset(
    {
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
        "CODEX_API_KEY",
        "CODEX_ACCESS_TOKEN",
        "CODEX_CHATGPT_BASE_URL",
        "CHATGPT_BASE_URL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "AZURE_OPENAI_API_KEY",
    }
)
SECRET_ENV = (
    "HACKATHON_RUNNER_TOKEN",
    "HACKATHON_MCP_TOKEN",
    "HACKATHON_ADMIN_TOKEN",
    "HACKATHON_EXTENSION_TOKEN",
    "OPENROUTER_API_KEY",
    "TYPESAFE_API_KEY",
)
VERSION_PATTERN = re.compile(r"(?:codex(?:-cli)?|claude(?:-code)?)?\s*\d+\.\d+\.\d+[a-zA-Z0-9.()+ -]*")
TOOL_ITEMS = {
    "commandExecution": "command",
    "fileChange": "files",
    "mcpToolCall": "mcp",
    "webSearch": "search",
    "collabToolCall": "agent",
    "dynamicToolCall": "other",
    "imageView": "other",
}


class NativeError(RuntimeError):
    def __init__(self, state: str, detail: str):
        super().__init__(detail)
        self.state = state


@dataclass
class TurnResult:
    state: str
    detail: str
    output: str = ""
    first_response_ms: float | None = None


def billing_indicators() -> list[str]:
    return sorted(BILLING_ENV.intersection(os.environ))


def native_env(include_mcp: bool = False) -> dict[str, str]:
    excluded = BILLING_ENV.union(
        SECRET_ENV,
        {
            "CODEX_CI",
            "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
            "CODEX_SESSION_ID",
            "CODEX_THREAD_ID",
            "CODEX_TOOL_CALL_ID",
            "CODEX_APP_TOOLS_PIPE_PATH",
        },
    )
    env = {name: value for name, value in os.environ.items() if name not in excluded}
    if include_mcp and os.environ.get("HACKATHON_MCP_TOKEN"):
        env["HACKATHON_MCP_TOKEN"] = os.environ["HACKATHON_MCP_TOKEN"]
    return env


def native_version(client: str) -> str:
    if client == "simulator":
        return "built-in"
    if not shutil.which(client):
        return "not installed"
    try:
        result = subprocess.run(
            [client, "--version"],
            check=True,
            capture_output=True,
            text=True,
            env=native_env(),
            timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    version = result.stdout.strip()
    return version if VERSION_PATTERN.fullmatch(version) else "unrecognized"


def _error_state(error: object) -> str:
    if not isinstance(error, dict):
        return "failed"
    info = error.get("codexErrorInfo")
    if info == "usageLimitExceeded":
        return "rate_limited"
    if info == "unauthorized":
        return "authentication_required"
    if info == "sandboxError":
        return "permission_required"
    if isinstance(info, dict):
        for fields in info.values():
            status = fields.get("httpStatusCode") if isinstance(fields, dict) else None
            if status == 429:
                return "rate_limited"
            if status in (401, 403):
                return "authentication_required"
    return "failed"


class Codex:
    """One private stdio process; only documented App Server JSON-RPC."""

    def __init__(
        self, repo: Path, mcp_url: str, lock_fd: int, on_progress: Callable[[], None] | None = None
    ):
        self.repo = repo
        self.mcp_url = mcp_url
        self.lock_fd = lock_fd
        self.process: asyncio.subprocess.Process | None = None
        self.reader: asyncio.Task[None] | None = None
        self.pending: dict[int, asyncio.Future] = {}
        self.serial = 0
        self.turn_id: str | None = None
        self.thread_id: str | None = None
        self.finished: asyncio.Future[dict] | None = None
        self.in_turn = False
        self.started = 0.0
        self.first_response_ms: float | None = None
        self.output = ""
        self.permission = False
        self.account_changed = False
        self.startup_ms: float | None = None
        self.validated = False
        self.on_progress = on_progress
        self.progress_revision = 0
        self.progress_phase = "starting"
        self.active_tools: dict[str, str] = {}
        self.finished_tools: set[str] = set()

    def reset_progress(self) -> None:
        self.active_tools.clear()
        self.finished_tools.clear()
        self._progress("starting")

    def progress(self) -> dict:
        tool = next(reversed(self.active_tools.values()), None)
        if self.progress_phase in {"responding", "permission_required"}:
            tool = None
        return {
            "phase": "tool" if tool else self.progress_phase,
            "tool": tool,
            "completed_tools": min(len(self.finished_tools), 100_000),
        }

    def _progress(self, phase: str) -> None:
        if self.progress_phase != "permission_required" or phase == "starting":
            self.progress_phase = phase
        self.progress_revision += 1
        if self.on_progress:
            self.on_progress()

    async def open(self) -> None:
        if self.process and self.process.returncode is None and self.validated:
            return
        if self.process:
            await self.close()
            self.thread_id = None
        started = time.monotonic()
        excluded = json.dumps(list(SECRET_ENV))
        self.process = await asyncio.create_subprocess_exec(
            "codex",
            "app-server",
            "--listen",
            "stdio://",
            "-c",
            'model_provider="openai"',
            "-c",
            'forced_login_method="chatgpt"',
            "-c",
            "mcp_servers.hackathon_hub.url=" + json.dumps(self.mcp_url),
            "-c",
            'mcp_servers.hackathon_hub.bearer_token_env_var="HACKATHON_MCP_TOKEN"',
            "-c",
            "mcp_servers.hackathon_hub.required=true",
            "-c",
            "shell_environment_policy.ignore_default_excludes=false",
            "-c",
            f"shell_environment_policy.exclude={excluded}",
            cwd=self.repo,
            env=native_env(include_mcp=True),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            pass_fds=(self.lock_fd,),
            start_new_session=True,
            limit=4 * 1024 * 1024,
        )
        self.reader = asyncio.create_task(self._read())
        await self.request(
            "initialize",
            {
                "clientInfo": {"name": "hackathon_hub", "title": "Hackathon Hub", "version": "0.1.0"},
            },
        )
        await self._send({"method": "initialized"})
        config = (
            await self.request(
                "config/read",
                {
                    "includeLayers": False,
                    "cwd": str(self.repo),
                },
            )
        ).get("config", {})
        stock = {
            "openai_base_url": "https://api.openai.com/v1",
            "chatgpt_base_url": "https://chatgpt.com/backend-api",
        }
        unsafe = [
            name
            for name, endpoint in stock.items()
            if str(config.get(name) or "").rstrip("/") not in ("", endpoint)
        ]
        if config.get("model_provider") not in (None, "openai"):
            unsafe.append("model_provider")
        if config.get("forced_login_method") not in (None, "chatgpt"):
            unsafe.append("forced_login_method")
        if config.get("service_tier") not in (None, "default"):
            unsafe.append("service_tier")
        if unsafe:
            raise NativeError(
                "authentication_required",
                "Review these Codex settings locally: " + ", ".join(unsafe),
            )
        mcp = (config.get("mcp_servers") or {}).get("hackathon_hub") or {}
        if mcp.get("url") != self.mcp_url or mcp.get("bearer_token_env_var") != "HACKATHON_MCP_TOKEN":
            raise NativeError(
                "authentication_required",
                "Codex did not confirm Hackathon Hub's configured MCP endpoint and token source.",
            )
        if mcp.get("http_headers") or mcp.get("env_http_headers") or mcp.get("command"):
            raise NativeError(
                "authentication_required", "Review conflicting Hackathon Hub MCP settings locally."
            )
        environment = config.get("shell_environment_policy") or {}
        explicit = {name.upper() for name in (environment.get("set") or {})}
        if explicit.intersection(SECRET_ENV + tuple(BILLING_ENV)):
            raise NativeError(
                "authentication_required",
                "Review explicit credential variables injected by Codex shell settings.",
            )
        if environment.get("ignore_default_excludes") is not False:
            raise NativeError(
                "authentication_required", "Codex did not confirm shell credential exclusions."
            )
        await self.check_account()
        self.startup_ms = round((time.monotonic() - started) * 1000, 2)
        self.validated = True

    async def check_account(self) -> None:
        account = await self.request("account/read", {"refreshToken": False})
        identity = account.get("account") or {}
        if identity.get("type") != "chatgpt" or not account.get("requiresOpenaiAuth"):
            raise NativeError(
                "authentication_required",
                "Sign in to Codex locally with managed ChatGPT subscription authentication.",
            )
        if "usage_based" in str(identity.get("planType", "")):
            raise NativeError(
                "authentication_required",
                "Codex reports usage-based workspace billing. Select your included subscription locally.",
            )
        self.account_changed = False

    async def check_usage(self) -> None:
        unavailable = (
            "Could not verify Codex subscription usage. Review this client and account locally."
        )
        try:
            snapshots = await self.request("account/rateLimits/read", {}, timeout=12)
        except NativeError as exc:
            if exc.state in ("rate_limited", "authentication_required"):
                raise
            raise NativeError("authentication_required", unavailable) from exc
        by_id = snapshots.get("rateLimitsByLimitId") or {}
        if not isinstance(by_id, dict):
            raise NativeError("authentication_required", unavailable)
        limits = [snapshots.get("rateLimits") or {}, *by_id.values()]
        included_window_seen = False
        for limit in limits:
            if not isinstance(limit, dict):
                raise NativeError("authentication_required", unavailable)
            credits = limit.get("credits") or {}
            if not isinstance(credits, dict):
                raise NativeError("authentication_required", unavailable)
            if credits.get("hasCredits") is True or credits.get("unlimited") is True:
                raise NativeError(
                    "authentication_required",
                    "Codex reports usable workspace credits. Review extra usage locally before dispatch.",
                )
            if limit.get("limitId") != "codex":
                continue
            percentages = [
                usage
                for window in (limit.get("primary"), limit.get("secondary"))
                if isinstance(window, dict)
                and type(usage := window.get("usedPercent")) in (int, float)
                and 0 <= usage < inf
            ]
            included_window_seen |= bool(percentages)
            if (
                limit.get("rateLimitReachedType")
                or limit.get("spendControlReached") is True
                or any(usage >= 100 for usage in percentages)
            ):
                raise NativeError(
                    "rate_limited",
                    "Codex reports a usage limit. Wait for reset or review the account locally.",
                )
        if not included_window_seen:
            raise NativeError("authentication_required", unavailable)

    async def check_model(self, model: str | None) -> None:
        if not model:
            return
        cursor = None
        for _ in range(6):
            catalog = await self.request(
                "model/list",
                {
                    "limit": 50,
                    "includeHidden": False,
                    "cursor": cursor,
                    "modelProvider": "openai",
                },
            )
            if any(
                item.get("model") == model and not item.get("hidden")
                for item in (catalog.get("data") or [])
            ):
                return
            cursor = catalog.get("nextCursor")
            if not cursor:
                break
        raise NativeError(
            "permission_required",
            "The selected model is unavailable in this Codex session. Choose an available model and resume.",
        )

    async def request(self, method: str, params: dict, timeout: float = 30.0) -> dict:
        self.serial += 1
        ident = self.serial
        future = asyncio.get_running_loop().create_future()
        self.pending[ident] = future
        try:
            await self._send({"id": ident, "method": method, "params": params})
            return await asyncio.wait_for(future, timeout)
        except (OSError, TimeoutError, ConnectionError) as exc:
            raise NativeError(
                "uncertain",
                f"Codex did not confirm {method}. Inspect the local checkout and native session.",
            ) from exc
        finally:
            self.pending.pop(ident, None)

    async def _send(self, frame: dict) -> None:
        if self.process is None or self.process.stdin is None:
            raise NativeError("uncertain", "Codex process is unavailable.")
        self.process.stdin.write(json.dumps(frame).encode() + b"\n")
        await self.process.stdin.drain()

    async def _read(self) -> None:
        assert self.process and self.process.stdout
        stdout = self.process.stdout
        try:
            while line := await stdout.readline():
                frame = json.loads(line)
                method, ident = frame.get("method"), frame.get("id")
                if method and ident is not None:
                    await self._decision(method, ident)
                elif method:
                    self._notify(method, frame.get("params") or {})
                elif ident in self.pending:
                    future = self.pending[ident]
                    if future.done():
                        continue
                    if rpc_error := frame.get("error"):
                        state = _error_state(rpc_error.get("data"))
                        future.set_exception(
                            NativeError(
                                state,
                                "Codex rejected a native protocol request. Check the native client and local settings.",
                            )
                        )
                    else:
                        future.set_result(frame.get("result") or {})
        except (ValueError, OSError, NativeError):
            pass
        finally:
            for future in [*self.pending.values(), self.finished]:
                if future is not None and not future.done():
                    future.set_exception(
                        NativeError(
                            "uncertain", "The local Codex event stream closed before confirmation."
                        )
                    )

    async def _decision(self, method: str, ident: int | str) -> None:
        decisions = {
            "item/commandExecution/requestApproval": {"decision": "decline"},
            "item/fileChange/requestApproval": {"decision": "decline"},
            "item/permissions/requestApproval": {"permissions": {}, "scope": "turn"},
            "mcpServer/elicitation/request": {"action": "decline", "content": None},
            "item/tool/requestUserInput": {"answers": {}},
        }
        if method in decisions:
            self.permission = True
            if self.in_turn:
                self._progress("permission_required")
            await self._send({"id": ident, "result": decisions[method]})
            return
        if method == "account/chatgptAuthTokens/refresh":
            self.account_changed = True
        else:
            self.permission = True
            if self.in_turn:
                self._progress("permission_required")
        await self._send(
            {"id": ident, "error": {"code": -32601, "message": "Local human action required"}}
        )

    def _notify(self, method: str, params: dict) -> None:
        if method == "account/updated":
            self.account_changed = params.get("authMode") != "chatgpt"
            return
        if not self.in_turn or params.get("threadId") != self.thread_id:
            return
        if self.turn_id and params.get("turnId", self.turn_id) != self.turn_id:
            return
        if method == "item/agentMessage/delta":
            if self.first_response_ms is None:
                self.first_response_ms = round((time.monotonic() - self.started) * 1000, 2)
            self._progress("responding")
        elif method in {"item/started", "item/completed"}:
            item = params.get("item") or {}
            kind, ident = item.get("type"), item.get("id")
            if kind == "agentMessage":
                if method == "item/completed":
                    self.output = str(item.get("text", ""))[-8000:]
                self._progress("responding")
            elif kind in TOOL_ITEMS and isinstance(ident, str):
                if method == "item/started" and ident not in self.finished_tools:
                    self.active_tools[ident] = TOOL_ITEMS[kind]
                if method == "item/completed":
                    self.active_tools.pop(ident, None)
                    self.finished_tools.add(ident)
                self._progress("working")
            elif kind in {"reasoning", "plan", "contextCompaction"}:
                self._progress("working")
        elif method in {
            "turn/started",
            "turn/plan/updated",
            "thread/tokenUsage/updated",
            "item/commandExecution/outputDelta",
            "item/reasoning/summaryTextDelta",
        }:
            self._progress("working")
        elif method == "turn/completed" and self.finished and not self.finished.done():
            native_turn = params.get("turn") or {}
            if self.turn_id in (None, native_turn.get("id")):
                self.finished.set_result(native_turn)

    async def prepare_thread(self, previous: str | None, model: str | None) -> str:
        params = {
            "cwd": str(self.repo),
            "sandbox": "workspace-write",
            "approvalPolicy": "on-request",
            "modelProvider": "openai",
        }
        if model:
            params["model"] = model
        if self.thread_id is not None and previous != self.thread_id:
            raise NativeError("uncertain", "The active native thread differs from the local checkpoint.")
        if self.thread_id is None:
            method = "thread/start"
            if previous:
                method = "thread/resume"
                params.update(threadId=previous, excludeTurns=True)
            thread = (await self.request(method, params, timeout=60)).get("thread") or {}
            if thread.get("modelProvider") != "openai":
                raise NativeError(
                    "authentication_required", "Codex did not confirm the built-in OpenAI provider."
                )
            if not isinstance(thread.get("id"), str) or (previous and thread["id"] != previous):
                raise NativeError("uncertain", "Codex did not confirm the dedicated thread.")
            self.thread_id = thread["id"]
        return self.thread_id

    async def interrupt(self) -> bool:
        if not self.in_turn or not self.turn_id:
            return False
        await self.request(
            "turn/interrupt",
            {
                "threadId": self.thread_id,
                "turnId": self.turn_id,
            },
            timeout=8,
        )
        return True

    async def turn(
        self,
        prompt: str,
        timeout: float,
        started_callback: Callable[[str], Awaitable[None]],
        *,
        model: str | None = None,
    ) -> TurnResult:
        if self.in_turn or not self.thread_id:
            raise NativeError("uncertain", "The dedicated Codex thread is unavailable or busy.")
        await self.check_account()
        await self.check_usage()
        if self.account_changed:
            raise NativeError(
                "authentication_required",
                "Codex authentication changed during preflight. Check sign-in locally.",
            )
        self.permission = False
        self.output = ""
        self.first_response_ms = None
        self.started = time.monotonic()
        self.turn_id = None
        self.finished = asyncio.get_running_loop().create_future()
        self.in_turn = True
        try:
            params = {
                "threadId": self.thread_id,
                "input": [{"type": "text", "text": prompt, "text_elements": []}],
                "cwd": str(self.repo),
                "approvalPolicy": "on-request",
                "sandboxPolicy": {
                    "type": "workspaceWrite",
                    "writableRoots": [str(self.repo)],
                    "networkAccess": False,
                },
            }
            if model:
                params["model"] = model
            result = await self.request("turn/start", params)
            self.turn_id = (result.get("turn") or {}).get("id")
            if not self.turn_id:
                raise NativeError("uncertain", "Codex did not report a native turn identifier.")
            await started_callback(self.turn_id)
            try:
                outcome = await asyncio.wait_for(asyncio.shield(self.finished), timeout)
            except TimeoutError:
                await self.interrupt()
                outcome = await asyncio.wait_for(asyncio.shield(self.finished), 10)
                if outcome.get("status") == "interrupted":
                    return TurnResult(
                        "interrupted", "Runtime limit reached and Codex confirmed interruption."
                    )
            if self.account_changed:
                return TurnResult(
                    "authentication_required", "Review the Codex sign-in locally before resuming."
                )
            if self.permission:
                return TurnResult(
                    "permission_required",
                    "A native request needs local human action. Open the task in a manual session after handoff.",
                )
            status = outcome.get("status")
            if status == "completed":
                return TurnResult(
                    "completed", "Codex finished the turn.", self.output, self.first_response_ms
                )
            if status == "interrupted":
                return TurnResult("interrupted", "Codex confirmed interruption.")
            state = _error_state(outcome.get("error")) if status == "failed" else "uncertain"
            details = {
                "rate_limited": "Codex reported a usage limit. Wait for reset or review the account locally.",
                "authentication_required": "Codex reported an authentication problem. Check subscription sign-in locally.",
                "permission_required": "Codex reported a sandbox or permission problem. Review it locally.",
                "failed": "Codex reported a failed turn. Review the native session locally.",
                "uncertain": "The Codex turn ended with an unknown state. Review the native session locally.",
            }
            return TurnResult(state, details[state], first_response_ms=self.first_response_ms)
        finally:
            self.in_turn = False
            self.turn_id = None
            if self.finished and self.finished.done() and not self.finished.cancelled():
                self.finished.exception()
            self.finished = None

    async def close(self) -> None:
        process = self.process
        self.process = None
        self.validated = False
        if not process:
            return
        if process.stdin:
            process.stdin.close()
        for sig in (None, signal.SIGTERM, signal.SIGKILL):
            if sig and process.returncode is None:
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    pass
            try:
                await asyncio.wait_for(process.wait(), 3)
                break
            except TimeoutError:
                continue
        if self.reader:
            try:
                await asyncio.wait_for(self.reader, 1)
            except TimeoutError:
                pass
