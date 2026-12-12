"""Drive the Manual MCP saver across the real Hub and companion transports."""

from __future__ import annotations

import asyncio
import json
import socket
from contextlib import asynccontextmanager

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from hub.app import Config, create_app
from hub.companion.bridge import Companion, Settings
from hub.companion.ledger import Ledger
from hub.coordination import bootstrap
from hub.store import Store


@asynccontextmanager
async def listen(app, listener):
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="error", access_log=False, timeout_graceful_shutdown=1)
    )
    serve = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(8):
            while not server.started:
                if serve.done():
                    await serve
                    raise AssertionError("Hub did not start")
                await asyncio.sleep(0.02)
        yield
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve, timeout=8)


@asynccontextmanager
async def connect(origin, token):
    async with httpx.AsyncClient(
        timeout=10, trust_env=False, headers={"Authorization": f"Bearer {token}"}
    ) as http:
        async with streamable_http_client(origin + "/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def call(session, name, arguments=None):
    response = await session.call_tool(name, arguments or {})
    assert not response.isError, name
    data = response.structuredContent
    assert data is not None, name
    return data.get("result", data)


async def wait_for_result(session, payload):
    async with asyncio.timeout(15):
        result = await call(session, "saver_decide", payload)
        assert result["status"] == "pending"
        assert result["job_id"]
        while result["status"] == "pending":
            await asyncio.sleep(0.15)
            result = await call(session, "saver_job_result", {"job_id": result["job_id"]})
        return result


def test_manual_mcp_shared_saver_reaches_openrouter_contract(tmp_path):
    async def exercise():
        db_path = tmp_path / "hub.sqlite3"
        store = Store(db_path)
        store.initialize()
        with store.transaction() as db:
            project, accounts = bootstrap(db, "Saver exercise", "Bryce", 1)
        participants = {entry["user_id"]: entry for entry in accounts}
        project_id = project["id"]
        provider_calls = []

        def openrouter(request):
            assert request.method == "POST"
            assert request.url == "https://openrouter.ai/api/alpha/decisions"
            assert request.headers["authorization"] == "Bearer fixture-openrouter-key"
            payload = json.loads(request.content)
            assert payload["model"] == "typesafe/jev-1.14-20261014"
            message = json.loads(payload["state"])[0]["record"]["body"]
            assert '"status":"online"' in message
            assert "/api/status" in message
            assert payload["questions"]["supports_contract"]["type"] == "noul"
            provider_calls.append(payload)
            return httpx.Response(
                200,
                json={
                    "id": "fixture-decision",
                    "model": "typesafe/jev-1.14-20261014",
                    "provider": "TypeSafe",
                    "answers": {"supports_contract": {"type": "noul", "noul": 0.98}},
                    "usage": {"input_tokens": 75, "output_tokens": 12, "cost": 0.00000315},
                },
            )

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
            app = create_app(Config(db_path, public_url=origin))
            async with (
                listen(app, listener),
                httpx.AsyncClient(base_url=origin, timeout=6, trust_env=False) as dashboard,
            ):
                assert (
                    await dashboard.post("/api/login", json={"token": participants["bryce"]["human"]})
                ).status_code == 200
                issue = await dashboard.post(
                    "/api/credentials",
                    params={"project": project_id},
                    json={"kind": "extension", "subject": "saver-companion"},
                )
                assert issue.status_code == 201
                token = issue.json()["token"]
                controls = await dashboard.patch(
                    "/api/saver", params={"project": project_id}, json={"enabled": True}
                )
                assert controls.status_code == 200
                task = (
                    (
                        await dashboard.post(
                            "/api/tasks",
                            params={"project": project_id},
                            json={
                                "title": "Integrate availability endpoint",
                                "objective": "Use the agreed JSON API",
                                "owner": "bryce-backend",
                                "acceptance_criteria": "The endpoint returns HTTP 200 with status online",
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                settings = Settings(
                    hub_url=origin, extension_token=token, openrouter_key="fixture-openrouter-key"
                )
                ledger_path = tmp_path / "companion.sqlite3"
                transport = httpx.MockTransport(openrouter)
                companion = Companion(Ledger(ledger_path), settings, provider_transport=transport)
                companion.start()
                try:
                    async with (
                        connect(origin, participants["nicholas"]["agent"]) as nicholas,
                        connect(origin, participants["bryce"]["agent"]) as bryce,
                    ):
                        assert (await call(nicholas, "whoami"))["id"] == "nicholas-frontend"
                        assert (await call(bryce, "whoami"))["id"] == "bryce-backend"
                        listed = {tool.name for tool in (await bryce.list_tools()).tools}
                        assert {
                            "send_message",
                            "saver_context",
                            "saver_decide",
                            "saver_job_result",
                        } <= listed
                        note = await call(
                            nicholas,
                            "send_message",
                            {
                                "message": {
                                    "recipient": "bryce-backend",
                                    "task_id": task["id"],
                                    "body": 'Confirmed GET /api/status returns {"status":"online"}.',
                                }
                            },
                        )
                        context = await call(bryce, "saver_context", {"task_id": task["id"]})
                        assert any(
                            row["field"] == "acceptance_criteria"
                            and row["value"] == "The endpoint returns HTTP 200 with status online"
                            for row in context["records"]
                        )
                        assert note["delivered_at"] is None
                        async with asyncio.timeout(12):
                            while True:
                                dashboard_saver = (
                                    (await dashboard.get("/api/saver", params={"project": project_id}))
                                    .raise_for_status()
                                    .json()
                                )
                                if (dashboard_saver["companion"] or {}).get("ready"):
                                    break
                                await asyncio.sleep(0.1)
                        data = {
                            "task_id": task["id"],
                            "references": [{"kind": "message", "id": note["id"]}],
                            "questions": {
                                "supports_contract": {
                                    "type": "noul",
                                    "instructions": "Does the evidence confirm GET /api/status reports online?",
                                }
                            },
                            "wait_ms": 0,
                        }
                        result = await wait_for_result(bryce, data)
                        job_id = result["job_id"]
                        assert result["status"] == "ok", result.get("reason")
                        assert result["answers"]["supports_contract"]["noul"] == 0.98
                        assert result["usage"]["input_tokens"] == 75
                        assert result["source_refs"][0]["id"] == note["id"]
                        assert len(provider_calls) == 1
                        projected = (
                            (await dashboard.get("/api/saver", params={"project": project_id}))
                            .raise_for_status()
                            .json()
                        )
                        assert job_id in {row["id"] for row in projected["jobs"]}
                        inbox = await call(bryce, "read_inbox")
                        assert any(
                            row["id"] == note["id"] and not row["acknowledged_at"] for row in inbox
                        )
                        await companion.shutdown()
                        companion = Companion(
                            Ledger(ledger_path), settings, provider_transport=transport
                        )
                        companion.start()
                        async with asyncio.timeout(12):
                            while not companion.connected:
                                await asyncio.sleep(0.1)
                        reused = await wait_for_result(
                            bryce, {**data, "idempotency_key": "fresh-request"}
                        )
                        assert reused["job_id"] != job_id
                        assert reused["status"] == "ok" and reused["cache_hit"]
                        assert len(provider_calls) == 1
                finally:
                    await companion.shutdown()

    asyncio.run(exercise())
