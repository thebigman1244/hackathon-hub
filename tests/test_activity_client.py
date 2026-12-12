import json
import shlex
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

import pytest

from hub import activity_client


def log(name, **values):
    members = {str: "stringValue", int: "intValue", bool: "boolValue"}
    return {
        "timeUnixNano": "1789038544000000000",
        "attributes": [
            {"key": key, "value": {members[type(value)]: value}}
            for key, value in {"event.name": name, **values}.items()
        ],
    }


def logs(*records):
    return {
        "resourceLogs": [
            {
                "resource": {"attributes": [{"key": "user.email", "value": {"stringValue": "PRIVATE"}}]},
                "scopeLogs": [{"logRecords": records}],
            }
        ]
    }


def test_codex_completed_usage_and_tool_failure():
    payload = logs(
        log(
            "codex.sse_event",
            **{
                "event.kind": "response.completed",
                "input_token_count": "900",
                "output_token_count": "200",
                "cached_token_count": 500,
                "cache_write_token_count": 0,
                "reasoning_token_count": 80,
                "tool_token_count": "1100",
            },
        ),
        log("codex.sse_event", **{"event.kind": "response.completed", "error.message": "PRIVATE"}),
        log(
            "codex.tool_result",
            tool_name="mcp__PRIVATE__some_tool",
            success="false",
            duration_ms="12",
            output="PRIVATE",
            arguments="PRIVATE",
        ),
    )
    rows = list(activity_client.observations("codex", json.loads(json.dumps(payload))))
    batches = list(activity_client.report_batches("codex", "session-a", rows))
    assert len(batches) == 1
    assert batches[0]["usage"] == {
        "input_tokens": 900,
        "output_tokens": 200,
        "cached_input_tokens": 500,
        "cache_write_tokens": 0,
        "reasoning_tokens": 80,
        "total_tokens": 1100,
    }
    assert [event["kind"] for event in batches[0]["events"]] == ["usage_reported", "tool_failed"]
    assert batches[0]["events"][1]["tool"] == "mcp"
    assert batches[0]["events"][1]["duration_ms"] == 12
    assert "PRIVATE" not in json.dumps(batches)
    assert batches == list(activity_client.report_batches("codex", "session-a", rows))
    other = next(activity_client.report_batches("codex", "session-b", rows))
    assert batches[0]["batch_id"] != other["batch_id"]


def test_claude_api_request_counts_cached_partitions_once_and_preserves_unknown():
    payload = logs(
        log(
            "api_request",
            input_tokens=73,
            output_tokens=22,
            cache_creation_tokens=10,
            cache_read_tokens=500,
        ),
        log("claude_code.api_request", input_tokens=20, output_tokens=30, cacheCreation=10),
        log("claude_code.user_prompt", **{"delivery.mode": "mid_turn", "prompt": "PRIVATE"}),
        log("claude_code.user_prompt", prompt="PRIVATE"),
        log("claude_code.assistant_response", response="PRIVATE"),
        log("claude_code.tool_decision", tool_name="Edit", decision="accept"),
    )
    rows = list(activity_client.observations("claude", json.loads(json.dumps(payload))))
    assert rows[0][1] == {
        "input_tokens": 583,
        "output_tokens": 22,
        "cached_input_tokens": 500,
        "cache_write_tokens": 10,
        "total_tokens": 605,
    }
    assert rows[1][1] == {"output_tokens": 30}
    assert [event["kind"] for event, _ in rows] == [
        "usage_reported",
        "usage_reported",
        "turn_started",
        "tool_started",
    ]
    assert rows[-1][0]["tool"] == "file_edit"
    assert "PRIVATE" not in json.dumps(rows)


@pytest.mark.parametrize("source", ["codex", "claude"])
def test_launcher_relays_only_allowlisted_data_to_coordinator(source, monkeypatch):
    requests = []

    class Coordinator(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, self.headers["Authorization"], json.loads(body)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    def start_client(command, *, env):
        assert "test-fixture-token" not in " ".join(command)
        assert "test-fixture-token" not in env.values()
        if source == "codex":
            assert command[1:4] == ["--no-daemon", "resume", "--last"]
            endpoint = next(value for value in command if value.startswith("otel.exporter=")).split('"')[
                1
            ]
            trace_endpoint = next(
                value for value in command if value.startswith("otel.trace_exporter=")
            ).split('"')[1]
            assert trace_endpoint == endpoint.removesuffix("/logs") + "/traces"
            payload = logs(log("codex.user_prompt", prompt="PRIVATE"))
        else:
            assert command[-1] == "--continue"
            endpoint = env["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"]
            assert env["OTEL_LOG_USER_PROMPTS"] == env["OTEL_LOG_TOOL_DETAILS"] == "0"
            payload = logs(log("claude_code.user_prompt", prompt="PRIVATE"))
        url = urlsplit(endpoint)
        assert url.hostname == "127.0.0.1"
        assert activity_client.post(endpoint, "/invalid/v1/logs", {}) == 404
        assert activity_client.post(endpoint, url.path, {}, json.dumps(payload).encode()) == 200
        assert activity_client.post(endpoint, url.path, {}, json.dumps(payload).encode()) == 200
        if source == "codex":
            trace = {
                "resourceSpans": [
                    {
                        "scopeSpans": [
                            {
                                "spans": [
                                    {
                                        "name": "irrelevant",
                                        "startTimeUnixNano": "1789038544000000000",
                                        "endTimeUnixNano": "1789038545050000000",
                                    },
                                    {
                                        "name": "session_task.turn",
                                        "startTimeUnixNano": "1789038544000000000",
                                        "endTimeUnixNano": "1789038545050000000",
                                        "traceId": "PRIVATE",
                                        "attributes": [
                                            {
                                                "key": "codex.turn.message",
                                                "value": {"stringValue": "PRIVATE"},
                                            }
                                        ],
                                    },
                                ]
                            }
                        ]
                    }
                ]
            }
            assert (
                activity_client.post(
                    endpoint, urlsplit(trace_endpoint).path, {}, json.dumps(trace).encode()
                )
                == 200
            )
        if source == "claude" and sys.platform != "win32":
            settings = json.loads(command[2])
            hook = settings["hooks"]["Stop"][0]["hooks"][0]
            assert shlex.split(hook["command"])[-1] == endpoint
            activity_client.turn_complete(endpoint)
        return 0

    monkeypatch.setattr(activity_client.subprocess, "call", start_client)
    with ThreadingHTTPServer(("127.0.0.1", 0), Coordinator) as hub:
        worker = Thread(target=hub.serve_forever, args=(0.1,))
        worker.start()
        try:
            result = activity_client.launch(
                source, f"http://127.0.0.1:{hub.server_port}", "test-fixture-token", source, resume=True
            )
        finally:
            hub.shutdown()
            worker.join()
    assert result == 0
    assert all(
        path == "/api/activity/report" and auth == "Bearer test-fixture-token"
        for path, auth, _ in requests
    )
    assert all("PRIVATE" not in json.dumps(data) for _, _, data in requests)
    batches = [data for _, _, data in requests]
    events = [data["events"][0]["kind"] for data in batches]
    assert events[0] == "session_started"
    assert events[-1] == "session_ended"
    assert events[1:3] == ["turn_started", "turn_started"]
    assert batches[1]["batch_id"] == batches[2]["batch_id"]
    if source == "codex":
        assert batches[3]["events"] == [
            {
                "kind": "turn_finished",
                "at": "2026-09-10T11:09:05.050000+00:00",
                "duration_ms": 1050.0,
            }
        ]
