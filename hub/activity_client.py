"""Opt-in telemetry relay for a single local native CLI process."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import warnings
from datetime import UTC, datetime
from getpass import GetPassWarning, getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

LOG_LIMIT = 4 * 1024 * 1024
COUNT_LIMIT = 10**10

CODEX_USAGE = {
    "input_token_count": "input_tokens",
    "output_token_count": "output_tokens",
    "cached_token_count": "cached_input_tokens",
    "cache_write_token_count": "cache_write_tokens",
    "reasoning_token_count": "reasoning_tokens",
    "tool_token_count": "total_tokens",
}

TOOLS = {
    "Agent": "agent",
    "Task": "agent",
    "spawn_agent": "agent",
    "Bash": "command",
    "exec_command": "command",
    "Shell": "command",
    "apply_patch": "file_edit",
    "Edit": "file_edit",
    "NotebookEdit": "file_edit",
    "Write": "file_edit",
    "Read": "file_read",
    "read_file": "file_read",
    "Glob": "search",
    "Grep": "search",
    "WebFetch": "search",
    "WebSearch": "search",
    "web_search": "search",
    "mcp_other": "mcp",
}


def objects(value):
    if isinstance(value, list):
        yield from (entry for entry in value if isinstance(entry, dict))


def attributes(record: dict) -> dict:
    data = {}
    for attribute in objects(record.get("attributes")):
        if isinstance(key := attribute.get("key"), str) and isinstance(
            value := attribute.get("value"), dict
        ):
            for kind in ("stringValue", "intValue", "doubleValue", "boolValue"):
                if kind in value:
                    data[key] = value[kind]
                    break
    return data


def unsigned(value, maximum: int = COUNT_LIMIT) -> int | None:
    if isinstance(value, str) and len(value) <= 20 and value.isascii() and value.isdecimal():
        value = int(value)
    return value if type(value) is int and 0 <= value <= maximum else None


def timestamp(value) -> str | None:
    nanos = unsigned(value, 2**64 - 1)
    if nanos:
        seconds, remainder = divmod(nanos, 10**9)
        return datetime.fromtimestamp(seconds, UTC).replace(microsecond=remainder // 1000).isoformat()
    return None


def duration(value) -> int | float | None:
    if type(value) is float:
        return value if 0 <= value <= 86_400_000 else None
    return unsigned(value, 86_400_000)


def tool_category(name, is_mcp: bool = False) -> str:
    if is_mcp or (isinstance(name, str) and name.startswith("mcp__")):
        return "mcp"
    return TOOLS.get(name, "other") if isinstance(name, str) else "other"


def emitted(data: dict, mapping: dict[str, str]) -> dict[str, int]:
    return {out: value for key, out in mapping.items() if (value := unsigned(data.get(key))) is not None}


def codex_observation(name, data: dict) -> tuple[str, dict] | None:
    if name == "codex.user_prompt":
        return "turn_started", {}
    if name == "codex.sse_event" and data.get("event.kind") == "response.completed":
        if usage := emitted(data, CODEX_USAGE):
            return "usage_reported", usage
    if name == "codex.tool_decision":
        if isinstance(decision := data.get("decision"), str) and decision.startswith("approved"):
            return "tool_started", {}
        if data.get("decision") in ("denied", "abort"):
            return "tool_failed", {}
    if name == "codex.tool_result":
        return ("tool_failed" if data.get("success") in (False, "false") else "tool_completed"), {}
    return None


def claude_observation(name, data: dict) -> tuple[str, dict] | None:
    if name in ("claude_code.user_prompt", "user_prompt") and not data.get("command_name"):
        if data.get("delivery.mode") != "mid_turn":
            return "turn_started", {}
    if name in ("claude_code.api_request", "api_request"):
        usage = emitted(
            data,
            {
                "output_tokens": "output_tokens",
                "cache_read_tokens": "cached_input_tokens",
                "cache_creation_tokens": "cache_write_tokens",
            },
        )
        uncached = unsigned(data.get("input_tokens"))
        if uncached is not None and {"cached_input_tokens", "cache_write_tokens"} <= usage.keys():
            usage["input_tokens"] = uncached + usage["cached_input_tokens"] + usage["cache_write_tokens"]
            if "output_tokens" in usage:
                usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        if usage:
            return "usage_reported", usage
    if name in ("claude_code.tool_decision", "tool_decision"):
        if data.get("decision") == "accept":
            return "tool_started", {}
        if data.get("decision") == "reject":
            return "tool_failed", {}
    if name in ("claude_code.tool_result", "tool_result"):
        return ("tool_failed" if data.get("success") in (False, "false") else "tool_completed"), {}
    return None


def observations(source: str, payload: dict):
    interpret = codex_observation if source == "codex" else claude_observation
    for resource in objects(payload.get("resourceLogs")):
        for scope in objects(resource.get("scopeLogs")):
            for record in objects(scope.get("logRecords")):
                data = attributes(record)
                name = data.get("event.name") or record.get("eventName")
                if not name and isinstance(body := record.get("body"), dict):
                    name = body.get("stringValue")
                result = interpret(name, data)
                if result is None:
                    continue
                kind, usage = result
                event = {"kind": kind}
                if at := timestamp(record.get("timeUnixNano")):
                    event["at"] = at
                if (elapsed := duration(data.get("duration_ms"))) is not None:
                    event["duration_ms"] = elapsed
                if kind.startswith("tool_"):
                    event["tool"] = tool_category(data.get("tool_name"), bool(data.get("mcp_server")))
                yield event, usage


def codex_turns(payload: dict):
    for resource in objects(payload.get("resourceSpans")):
        for scope in objects(resource.get("scopeSpans")):
            for span in objects(scope.get("spans")):
                if span.get("name") != "session_task.turn":
                    continue
                start = unsigned(span.get("startTimeUnixNano"), 2**64 - 1)
                end = unsigned(span.get("endTimeUnixNano"), 2**64 - 1)
                if start and end and start <= end:
                    event = {"kind": "turn_finished", "at": timestamp(end)}
                    if (elapsed := duration((end - start) / 10**6)) is not None:
                        event["duration_ms"] = elapsed
                    yield event, {}


def report_batches(source: str, session: str, rows: list[tuple[dict, dict]]):
    for start in range(0, len(rows), 40):
        chunk = rows[start : start + 40]
        usage: dict[str, int] = {}
        events = [event for event, _ in chunk]
        for _, counters in chunk:
            for key, count in counters.items():
                usage[key] = usage.get(key, 0) + count
        encoded = json.dumps(chunk, sort_keys=True).encode()
        batch_id = hashlib.sha256(f"{session}:{start}:".encode() + encoded).hexdigest()
        yield {"source": source, "batch_id": batch_id, "events": events, "usage": usage}


def codex_command(executable: str, endpoint: str, resume: bool) -> list[str]:
    command = [executable, "--no-daemon"]
    if resume:
        command += ["resume", "--last"]

    def exporter(url: str) -> str:
        return "{ otlp-http = { endpoint = " + json.dumps(url) + ', protocol = "json" } }'

    return command + [
        "-c",
        "otel.exporter=" + exporter(endpoint),
        "-c",
        "otel.trace_exporter=" + exporter(endpoint.removesuffix("/logs") + "/traces"),
        "-c",
        "otel.log_user_prompt=false",
        "-c",
        "otel.log_agent_responses=false",
        "-c",
        "otel.log_guardian_assessments=false",
        "-c",
        "otel.log_sse_deltas=false",
        "-c",
        "otel.tool_result.max_bytes=0",
    ]


def claude_command(executable: str, endpoint: str, resume: bool) -> list[str]:
    stop = [sys.executable, str(Path(__file__).resolve()), "_turn_complete", endpoint]
    stop_command = subprocess.list2cmdline(stop) if os.name == "nt" else shlex.join(stop)
    # This flag only configures the Stop hook. Claude merges the existing user and project settings.
    settings = {
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": stop_command, "timeout": 2}]}]}
    }
    return [executable, "--settings", json.dumps(settings)] + (["--continue"] if resume else [])


def client_env(source: str, endpoint: str) -> dict:
    environment = os.environ.copy()
    for key in ("NO_PROXY", "no_proxy"):
        environment[key] = ",".join(filter(None, (environment.get(key), "127.0.0.1")))
    if source == "codex":
        environment["OTEL_BLRP_SCHEDULE_DELAY"] = "1000"
        environment["OTEL_BSP_SCHEDULE_DELAY"] = "1000"
        return environment
    environment.update(
        {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
            "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "0",
            "ENABLE_ENHANCED_TELEMETRY_BETA": "0",
            "OTEL_METRICS_EXPORTER": "none",
            "OTEL_TRACES_EXPORTER": "none",
            "OTEL_LOGS_EXPORTER": "otlp",
            "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": endpoint,
            "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json",
            "OTEL_EXPORTER_OTLP_LOGS_COMPRESSION": "none",
            "OTEL_LOGS_EXPORT_INTERVAL": "1000",
            "OTEL_LOG_USER_PROMPTS": "0",
            "OTEL_LOG_ASSISTANT_RESPONSES": "0",
            "OTEL_LOG_TOOL_DETAILS": "0",
            "OTEL_LOG_TOOL_CONTENT": "0",
            "OTEL_LOG_RAW_API_BODIES": "0",
            "OTEL_LOG_MANAGED_SETTINGS": "0",
            "OTEL_METRICS_INCLUDE_ACCOUNT_UUID": "false",
            "OTEL_METRICS_INCLUDE_REPOSITORY": "false",
            "OTEL_METRICS_INCLUDE_RESOURCE_ATTRIBUTES": "false",
            "OTEL_RESOURCE_INCLUDE_HOST": "0",
        }
    )
    return environment


def coordinator_url(value: str) -> str:
    raw = value.strip()
    try:
        url = urlsplit(raw)
        _ = url.port
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use an HTTPS Hub dashboard origin.") from exc
    if (
        any(char.isspace() or ord(char) < 32 for char in raw)
        or url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or url.scheme == "http"
        and url.hostname not in ("localhost", "127.0.0.1", "::1")
    ):
        raise argparse.ArgumentTypeError(
            "Use an HTTPS Hub dashboard origin. HTTP is allowed for loopback."
        )
    return raw.rstrip("/")


def post(origin: str, path: str, headers: dict, body: bytes = b"", timeout: float = 3) -> int:
    url = urlsplit(origin)
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    transport = connection(url.hostname, url.port, timeout=timeout)
    try:
        transport.request("POST", path, body=body, headers=headers)
        with transport.getresponse() as response:
            return response.status
    finally:
        transport.close()


def turn_complete(endpoint: str) -> None:
    # The hook's stdin can contain private chat text. It is never read by the relay.
    try:
        url = urlsplit(endpoint)
        if url.scheme == "http" and url.hostname == "127.0.0.1":
            post(endpoint, url.path.removesuffix("/v1/logs") + "/turn-complete", {}, timeout=1)
    except (http.client.HTTPException, ValueError, OSError):
        pass


def launch(source: str, hub: str, token: str, executable: str, *, resume: bool) -> int:
    session = secrets.token_urlsafe(32)
    logs_path = f"/{session}/v1/logs"
    traces_path = f"/{session}/v1/traces"
    stop_path = f"/{session}/turn-complete"
    rejected = False
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def report(rows: list[tuple[dict, dict]]) -> bool:
        nonlocal rejected
        for batch in report_batches(source, session, rows):
            try:
                status = post(hub, "/api/activity/report", headers, json.dumps(batch).encode())
            except (http.client.HTTPException, OSError):
                return False
            if status in (401, 403):
                rejected = True
                return True
            if status != 200:
                return False
        return True

    class Receiver(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(4)
            super().setup()

        def log_message(self, format, *args) -> None:
            pass

        def do_POST(self) -> None:
            if (
                self.path.isascii()
                and source == "claude"
                and secrets.compare_digest(self.path, stop_path)
            ):
                event = {"kind": "turn_completed", "at": datetime.now(UTC).isoformat()}
                self.reply(200 if report([(event, {})]) else 503)
                return
            is_logs = self.path.isascii() and secrets.compare_digest(self.path, logs_path)
            is_traces = (
                self.path.isascii()
                and source == "codex"
                and secrets.compare_digest(self.path, traces_path)
            )
            if not is_logs and not is_traces:
                self.reply(404)
                return
            length = unsigned(self.headers.get("Content-Length"), LOG_LIMIT)
            if length is None:
                self.reply(413)
                return
            try:
                payload = json.loads(self.rfile.read(length))
                rows = []
                if isinstance(payload, dict):
                    rows = list(codex_turns(payload) if is_traces else observations(source, payload))
            except (ValueError, RecursionError, OSError):
                self.reply(400)
                return
            self.reply(200 if report(rows) else 503)

        def reply(self, status: int) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
            except OSError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as relay:
        endpoint = f"http://127.0.0.1:{relay.server_port}{logs_path}"
        worker = Thread(target=relay.serve_forever, args=(0.1,), daemon=True)
        worker.start()
        command = codex_command if source == "codex" else claude_command
        try:
            started = {"kind": "session_started", "at": datetime.now(UTC).isoformat()}
            if not report([(started, {})]) or rejected:
                raise ValueError("The Hub did not accept the Activity credential.")
            try:
                return subprocess.call(
                    command(executable, endpoint, resume), env=client_env(source, endpoint)
                )
            finally:
                ended = {"kind": "session_ended", "at": datetime.now(UTC).isoformat()}
                report([(ended, {})])
        finally:
            relay.shutdown()
            worker.join()
            if rejected:
                print("The Hub rejected the Activity credential.", file=sys.stderr)


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "_turn_complete":
        turn_complete(sys.argv[2])
        return 0
    parser = argparse.ArgumentParser(description="Share activity from one local native coding session.")
    parser.add_argument("source", choices=("codex", "claude"))
    parser.add_argument("--hub", required=True, type=coordinator_url)
    parser.add_argument(
        "--resume", action="store_true", help="Continue this checkout's latest native session."
    )
    args = parser.parse_args()
    executable = shutil.which(args.source)
    if not executable:
        parser.error(f"Install {args.source} and make it available in your terminal.")
    if not sys.stdin.isatty():
        parser.error("Open a terminal to enter an Activity credential privately.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            token = getpass("Activity credential: ").strip()
        if (
            not token
            or not token.isascii()
            or any(not (char.isalnum() or char in "-_") for char in token)
        ):
            parser.error("Enter the Activity & Usage credential.")
        return launch(args.source, args.hub, token, executable, resume=args.resume)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, GetPassWarning) as exc:
        print(f"Activity setup failed. {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
