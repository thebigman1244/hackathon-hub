import asyncio
import json
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from hub.app import MAX_REQUEST_BYTES, Config, create_app
from hub.coordination import bootstrap
from hub.store import HubError, Store, digest, revoke


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def seeded(tmp_path):
    path = tmp_path / "test.sqlite3"
    store = Store(path)
    store.initialize()
    with store.transaction() as db:
        project, credentials = bootstrap(db, "Acceptance Exercise", "Bryce", 30)
    return path, project["id"], {item["user_id"]: item for item in credentials}


@pytest.fixture
def team(seeded):
    path, pid, accounts = seeded
    with TestClient(create_app(Config(path, public_url="http://testserver", demo=True))) as client:
        assert client.post("/api/login", json={"token": accounts["bryce"]["human"]}).status_code == 200
        yield client, path, pid, accounts


def tool(client, token: str, name: str, arguments: dict) -> dict:
    headers = {**auth(token), "Accept": "application/json, text/event-stream"}
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def create_task(client, title="Define persistence", **fields):
    response = client.post("/api/tasks", json={"title": title, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def test_shared_dashboard_link_preserves_cross_origin_protection(tmp_path):
    index = tmp_path / "index.html"
    index.write_text("<title>Hackathon Hub</title>")
    browser_link = {
        "Sec-Fetch-Site": "cross-site",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Dest": "document",
    }
    config = Config(tmp_path / "hub.sqlite3", public_url="http://testserver", frontend=tmp_path)
    with TestClient(create_app(config)) as client:
        reply = client.get("/", headers=browser_link)
        assert reply.status_code == 200
        assert reply.text == index.read_text()
        assert client.get("/", headers={**browser_link, "Sec-Fetch-Dest": "iframe"}).status_code == 403
        assert (
            client.get("/", headers={**browser_link, "Origin": "https://other.example"}).status_code
            == 403
        )
        assert client.post("/api/login", headers=browser_link, json={}).status_code == 403
        assert client.get("/api/state", headers=browser_link).status_code == 403
        assert client.get("/mcp", headers=browser_link).status_code == 403


def test_roles_credentials_and_revocation(team):
    client, path, pid, accounts = team
    state = client.get("/api/state").json()
    assert state["project"]["id"] == pid
    agent_ids = [agent["id"] for agent in state["agents"]]
    assert agent_ids.count("jayus-reviewer") == 1
    assert [aid for aid in agent_ids if aid != "jayus-reviewer"] == [
        "vihaan-orchestrator",
        "bryce-backend",
        "nicholas-frontend",
    ]
    assert "hhub_" not in json.dumps(state)
    assert all(record["human"] != record["runner"] != record["agent"] for record in accounts.values())
    assert client.post("/api/login", json={"token": accounts["bryce"]["agent"]}).status_code == 401
    assert client.get("/mcp", headers=auth(accounts["bryce"]["runner"])).status_code == 401
    assert client.get("/mcp", headers=auth("x" * 65)).status_code == 401
    assert (
        client.post(
            "/api/projects", headers={"Origin": "https://somewhere.example"}, json={"name": "Cross Site"}
        ).status_code
        == 403
    )
    assert (
        client.post("/api/login", json={"token": accounts["nicholas"]["human"]}).json()["role"]
        == "member"
    )
    assert client.post("/api/projects", json={"name": "Admin Only"}).status_code == 403
    assert (
        client.post("/api/controls", json={"action": "pause", "agent_id": "bryce-backend"}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/controls", json={"action": "pause", "agent_id": "nicholas-frontend"}
        ).status_code
        == 200
    )

    with Store(path).transaction() as db:
        revoke(db, "agent", "bryce-backend", pid)
        revoke(db, "human", "nicholas", None)
    assert client.get("/api/state").status_code == 401
    assert client.get("/mcp", headers=auth(accounts["bryce"]["agent"])).status_code == 401
    with Store(path).read() as db:
        assert all(
            not row["digest"].startswith("hhub_") for row in db.execute("SELECT digest FROM credentials")
        )


def test_body_limit_also_applies_to_chunked_api_and_mcp_requests(team):
    client, _, _, accounts = team
    for path, headers in (
        ("/api/projects", {"Content-Type": "application/json"}),
        ("/mcp", {**auth(accounts["bryce"]["agent"]), "Content-Type": "application/json"}),
    ):
        oversized = client.post(path, content=iter((b" " * MAX_REQUEST_BYTES, b"{}")), headers=headers)
        assert oversized.request.headers.get("content-length") is None
        assert oversized.status_code == 413
    response = client.post(
        "/api/projects",
        content=iter((b'{"name":', b'"Chunked project"}')),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 201


def test_admin_issues_separate_credentials_for_a_dashboard_project(team):
    client, path, initial_project, accounts = team
    project = client.post("/api/projects", json={"name": "New exercise"}).json()["id"]
    params = {"project": project}
    agent_subject = {"subject": "bryce-backend", "expires_days": 1}
    assert client.post("/api/credentials", json={**agent_subject, "kind": "agent"}).status_code == 422
    assert (
        client.post(
            "/api/credentials", params=params, json={**agent_subject, "kind": "human"}
        ).status_code
        == 422
    )
    issued = []
    for kind in ("agent", "runner"):
        response = client.post("/api/credentials", params=params, json={**agent_subject, "kind": kind})
        assert response.status_code == 201
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["mcp_url"] == "http://testserver/mcp"
        assert response.json()["project_id"] == project
        issued.append(response.json()["token"])

    actor = tool(client, issued[0], "whoami", {})["structuredContent"]
    assert actor["id"] == "bryce-backend" and actor["project_id"] == project
    original = tool(client, accounts["bryce"]["agent"], "whoami", {})["structuredContent"]
    assert original["project_id"] == initial_project
    assert (
        client.post(
            "/api/runner/heartbeat",
            headers=auth(issued[1]),
            json={"device": "demo", "capability": "simulator"},
        ).json()["project_id"]
        == project
    )
    assert client.get("/mcp", headers=auth(issued[1])).status_code == 401
    state = client.get("/api/state", params=params).text
    assert "credential.issued" in state and not any(token in state for token in issued)
    with Store(path).read() as db:
        stored = {row["digest"] for row in db.execute("SELECT digest FROM credentials")}
        assert all(digest(token) in stored and token not in stored for token in issued)
    assert client.post("/api/login", json={"token": accounts["nicholas"]["human"]}).status_code == 200
    assert (
        client.post(
            "/api/credentials", params=params, json={**agent_subject, "kind": "agent"}
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "url",
    ["https://[bad-host", "https://github.com:bad/repo", "https://token@github.com/org/repo"],
)
def test_bad_repository_urls_return_validation_error(team, url):
    client, _, _, _ = team
    result = client.patch("/api/project", json={"repo_url": url})
    assert result.status_code == 422
    assert url not in result.text


def test_runner_persists_only_safe_git_link_values(team):
    client, _, _, accounts = team
    client.patch("/api/agents/bryce-backend", json={"mode": "runner", "confirm_handoff": True})
    result = client.post(
        "/api/runner/heartbeat",
        headers=auth(accounts["bryce"]["runner"]),
        json={
            "device": "development-device",
            "capability": "simulator",
            "git": {
                "repo_url": "https://github.com/org/repo",
                "remote": "git@github.com:org/repo.git",
                "commit_url": "javascript:alert(1)",
            },
        },
    )
    assert result.status_code == 200
    state = client.get("/api/state").json()
    observed = next(agent["git"] for agent in state["agents"] if agent["id"] == "bryce-backend")
    assert observed["repo_url"] == "https://github.com/org/repo"
    assert observed["remote"] == "git@github.com:org/repo.git"
    assert observed["commit_url"] == ""


def test_live_data_cannot_be_opened_in_demo(tmp_path):
    store = Store(tmp_path / "database.sqlite3")
    store.initialize(demo=False)
    with pytest.raises(HubError, match="other operating environment"):
        store.initialize(demo=True)
    store.initialize(demo=False)
    assert store.ready()


def test_human_task_update_and_atomic_claim(team):
    client, _, _, accounts = team
    dependency = create_task(client, "Contract")
    task = create_task(client, "Storage", status="ready", dependencies=[dependency["id"]])
    assert tool(client, accounts["bryce"]["agent"], "claim_task", {"task_id": task["id"]})["isError"]
    cycle = client.patch(
        f"/api/tasks/{dependency['id']}",
        json={"revision": dependency["revision"], "dependencies": [task["id"]]},
    )
    assert cycle.status_code == 409
    invalid = client.patch(
        f"/api/tasks/{task['id']}", json={"revision": task["revision"], "status": "done"}
    )
    assert invalid.status_code == 409
    eligible = create_task(client, "One claim only", status="ready")

    def attempt(user):
        return tool(client, accounts[user]["agent"], "claim_task", {"task_id": eligible["id"]})

    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(attempt, ["bryce", "nicholas"]))
    assert sum(not item["isError"] for item in results) == 1
    won = next(item["structuredContent"] for item in results if not item["isError"])
    assert won["status"] == "in_progress"
    stale = client.patch(
        f"/api/tasks/{eligible['id']}", json={"revision": eligible["revision"], "title": "Stale edit"}
    )
    assert stale.status_code == 409
    cannot_handoff = client.patch(
        f"/api/agents/{won['owner']}",
        json={"mode": "runner", "confirm_handoff": True},
    )
    assert cannot_handoff.status_code == 409
    board = client.get("/api/state").json()
    assert next(task for task in board["tasks"] if task["id"] == won["id"])["owner"] == won["owner"]


def test_cannot_enter_review_while_adding_an_unfinished_dependency(team):
    client, _, _, accounts = team
    dependency = create_task(client, "Unfinished contract")
    task = create_task(client, "Storage", status="ready")
    active = tool(client, accounts["bryce"]["agent"], "claim_task", {"task_id": task["id"]})[
        "structuredContent"
    ]
    response = client.patch(
        f"/api/tasks/{task['id']}",
        json={"revision": active["revision"], "status": "review", "dependencies": [dependency["id"]]},
    )
    assert response.status_code == 409
    state = client.get("/api/state").json()
    persisted = next(item for item in state["tasks"] if item["id"] == task["id"])
    assert persisted["status"] == "in_progress" and persisted["dependencies"] == []


def test_message_durability_replies_with_correct_sender_and_project_scope(team):
    client, path, pid, accounts = team
    bryce = accounts["bryce"]["agent"]
    nicholas = accounts["nicholas"]["agent"]
    fake = tool(
        client,
        bryce,
        "send_message",
        {
            "message": {
                "recipient": "nicholas-frontend",
                "body": "hello",
                "sender": "vihaan-orchestrator",
            },
        },
    )
    assert fake["isError"]

    created = tool(
        client,
        bryce,
        "send_message",
        {
            "message": {
                "recipient": "nicholas-frontend",
                "body": f"What fields? {bryce}",
                "type": "question",
            },
        },
    )["structuredContent"]
    assert created["sender"] == "bryce-backend" and created["delivered_at"] is None
    assert bryce not in created["body"] and "[redacted]" in created["body"]

    # A second ASGI lifespan over the same SQLite file checks restart durability.
    with TestClient(create_app(Config(path, public_url="http://testserver", demo=True))) as restarted:
        assert (
            restarted.post("/api/login", json={"token": accounts["bryce"]["human"]}).status_code == 200
        )
        assert [message["id"] for message in restarted.get("/api/state").json()["messages"]] == [
            created["id"]
        ]
        result = tool(restarted, nicholas, "read_inbox", {})["structuredContent"]["result"]
        assert result[0]["id"] == created["id"] and result[0]["delivered_at"]
        assert result[0]["acknowledged_at"] is None
        assert tool(restarted, bryce, "acknowledge_message", {"message_id": created["id"]})["isError"]
        acknowledged = tool(
            restarted,
            nicholas,
            "acknowledge_message",
            {
                "message_id": created["id"],
                "acted": True,
            },
        )["structuredContent"]
        assert acknowledged["acknowledged_at"] and acknowledged["acted_at"]
        reply = tool(
            restarted,
            nicholas,
            "send_message",
            {
                "message": {
                    "recipient": "bryce-backend",
                    "body": "A name and key",
                    "reply_to": created["id"],
                },
            },
        )["structuredContent"]
        assert (
            reply["id"] != created["id"]
            and reply["type"] == "reply"
            and reply["sender"] == "nicholas-frontend"
        )
        assert reply["reply_to"] == created["id"]
        assert not tool(restarted, accounts["vihaan"]["agent"], "read_inbox", {})["structuredContent"][
            "result"
        ]
        assert tool(restarted, bryce, "whoami", {})["structuredContent"]["project_id"] == pid
        new = restarted.post(
            "/api/projects", json={"name": "Other project", "brief": "Separate scope"}
        ).json()
        state = restarted.get("/api/state", params={"project": new["id"]}).json()
        assert state["messages"] == [] and state["project"]["brief"] == "Separate scope"
        cross_scope = tool(restarted, bryce, "get_project_state", {"project": new["id"]})
        # FastMCP may ignore unknown outer arguments, but the credential always controls scope.
        assert cross_scope.get("isError") or cross_scope["structuredContent"]["project"]["id"] == pid


@pytest.mark.parametrize("failure", ["permission_required", "authentication_required", "rate_limited"])
def test_runner_pause_reconnect_permission_and_no_second_dispatch(team, failure):
    client, _, pid, accounts = team
    agent_id = "bryce-backend"
    task = create_task(client, status="ready", owner=agent_id)
    second = create_task(client, "Next work", status="ready", owner=agent_id)
    assert client.patch(f"/api/agents/{agent_id}", json={"mode": "runner"}).status_code == 409
    assert (
        client.patch(
            f"/api/agents/{agent_id}", json={"mode": "runner", "confirm_handoff": True}
        ).status_code
        == 200
    )

    headers = auth(accounts["bryce"]["runner"])
    device = {"device": "test-device"}
    heartbeat = {**device, "capability": "simulator", "client_version": "local acceptance simulator"}
    assert (
        client.post("/api/runner/heartbeat", headers=headers, json=heartbeat).json()["project_id"] == pid
    )
    assert (
        client.post(
            "/api/runner/heartbeat",
            headers=headers,
            json={**heartbeat, "device": "different-device"},
        ).status_code
        == 409
    )
    client.post("/api/controls", json={"action": "pause"})
    assert client.post("/api/runner/claim", headers=headers, json=device).json()["run"] is None
    client.post("/api/controls", json={"action": "resume"})
    run = client.post("/api/runner/claim", headers=headers, json=device).json()["run"]
    assert run["task"]["id"] == task["id"] and run["state"] == "active"
    assert client.post("/api/runner/claim", headers=headers, json=device).json()["run"] is None
    assert tool(client, accounts["bryce"]["agent"], "claim_task", {"task_id": second["id"]})["isError"]
    assert client.post("/api/runner/disconnect", headers=headers, json=device).status_code == 200
    assert (
        client.post("/api/controls", json={"action": "interrupt", "agent_id": agent_id}).json()[
            "interrupt"
        ]
        == "pending"
    )
    state = client.get("/api/state").json()
    assert next(agent for agent in state["agents"] if agent["id"] == agent_id)["connection"] == "offline"
    assert state["runs"][0]["state"] == "active"
    returned = client.post("/api/runner/heartbeat", headers=headers, json=heartbeat).json()["run"]
    assert returned["id"] == run["id"] and returned["interrupt"] == "pending"
    assert (
        client.patch(
            f"/api/agents/{agent_id}", json={"mode": "manual", "confirm_handoff": True}
        ).status_code
        == 409
    )

    updated = client.patch(
        f"/api/runner/runs/{run['id']}",
        headers=headers,
        json={**device, "state": failure, "detail": "Action required on the laptop"},
    )
    assert updated.status_code == 200
    assert updated.json()["interrupt"] != "completed"
    assert (
        client.patch(
            f"/api/runner/runs/{run['id']}",
            headers=headers,
            json={**device, "state": failure},
        ).status_code
        == 200
    )
    state = client.get("/api/state").json()
    assert next(item for item in state["tasks"] if item["id"] == task["id"])["status"] == "blocked"
    assert next(agent for agent in state["agents"] if agent["id"] == agent_id)["paused"]
    assert len(state["runs"]) == 1


def test_claude_checkpoint_reports_presence_and_allows_manual_claim(seeded):
    path, _, accounts = seeded
    agent_id = "vihaan-orchestrator"
    with TestClient(create_app(Config(path, public_url="http://testserver"))) as client:
        client.post("/api/login", json={"token": accounts["bryce"]["human"]}).raise_for_status()
        client.patch(
            f"/api/agents/{agent_id}", json={"mode": "runner", "confirm_handoff": True}
        ).raise_for_status()
        task = create_task(client, "Define a contract", status="ready", owner=agent_id)
        headers = auth(accounts["vihaan"]["runner"])
        device = {"device": "manual-observer"}
        client.post(
            "/api/runner/heartbeat",
            headers=headers,
            json={
                **device,
                "capability": "manual_checkpoint",
                "checkpoint": "Human starts Claude Code",
            },
        ).raise_for_status()
        response = client.post("/api/runner/claim", headers=headers, json=device).raise_for_status()
        assert response.json()["run"] is None
        claim = tool(client, accounts["vihaan"]["agent"], "claim_task", {"task_id": task["id"]})
        assert not claim.get("isError") and claim["structuredContent"]["status"] == "in_progress"


def test_active_mcp_client_can_take_ready_claude_work_without_a_presence_monitor(team):
    client, _, _, accounts = team
    target = "nicholas-frontend"
    client.patch(
        f"/api/agents/{target}", json={"mode": "runner", "confirm_handoff": True}
    ).raise_for_status()
    headers = {**auth(accounts["nicholas"]["agent"]), "Accept": "application/json, text/event-stream"}
    client.post(
        "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    ).raise_for_status()
    agent = next(agent for agent in client.get("/api/state").json()["agents"] if agent["id"] == target)
    assert agent["mcp_last_seen"] and agent["connection"] == "offline" and not agent["last_seen"]
    activity = next(
        row for row in client.get("/api/activity").json()["agents"] if row["agent_id"] == target
    )
    assert activity["mcp"]["calls"] == 0

    dependency = create_task(client, "Publish interface", owner="bryce-backend")
    create_task(
        client,
        "Wire the login endpoint",
        owner=target,
        status="ready",
        priority="urgent",
        dependencies=[dependency["id"]],
    )
    create_task(client, "Work for someone else", owner="bryce-backend", status="ready")
    eligible = create_task(client, "Build the login form", owner=target, status="ready", priority="high")
    create_task(client, "Polish the form", owner=target, status="ready", priority="low")

    def poll(_):
        return tool(client, accounts["nicholas"]["agent"], "claim_next_task", {})["structuredContent"]

    client.post("/api/controls", json={"action": "pause"}).raise_for_status()
    assert poll(None) == {"task": None, "reason": "paused"}
    client.post("/api/controls", json={"action": "resume"}).raise_for_status()
    with ThreadPoolExecutor(max_workers=2) as worker:
        first, second = sorted(worker.map(poll, range(2)), key=lambda result: result["reason"])
    assert first == {"task": None, "reason": "already_working"}
    assert second["reason"] == "claimed" and second["task"]["id"] == eligible["id"]


def test_runner_wakes_for_a_peers_reply_to_its_blocked_task(team, monkeypatch):
    client, _, _, accounts = team
    monkeypatch.setattr("hub.dispatch.MIN_SECONDS_BETWEEN_TURNS", 0)
    backend, frontend = "bryce-backend", "nicholas-frontend"
    bryce, nicholas = accounts["bryce"]["agent"], accounts["nicholas"]["agent"]
    blocked = create_task(client, "Integrate the frontend", owner=backend, status="ready")
    client.patch(
        f"/api/tasks/{blocked['id']}",
        json={"revision": blocked["revision"], "status": "blocked", "blocker": "Waiting for frontend"},
    ).raise_for_status()
    client.patch(
        f"/api/agents/{backend}", json={"mode": "runner", "confirm_handoff": True}
    ).raise_for_status()
    headers = auth(accounts["bryce"]["runner"])
    device = {"device": "handoff-runner"}
    client.post(
        "/api/runner/heartbeat", headers=headers, json={**device, "capability": "simulator"}
    ).raise_for_status()

    def send(token, recipient, **fields):
        return tool(
            client,
            token,
            "send_message",
            {
                "message": {
                    "recipient": recipient,
                    "body": "Check the integration",
                    **fields,
                }
            },
        )

    def claim():
        return (
            client.post("/api/runner/claim", headers=headers, json=device)
            .raise_for_status()
            .json()["run"]
        )

    send(nicholas, backend, task_id=blocked["id"], type="status")
    send(nicholas, backend, type="handoff")
    note = send(bryce, frontend, task_id=blocked["id"], type="note")["structuredContent"]
    send(nicholas, backend, reply_to=note["id"])
    assert claim() is None
    question = send(bryce, frontend, task_id=blocked["id"], type="question")["structuredContent"]
    unrelated = create_task(client, "Work on another item", owner=frontend, status="ready")
    bad_reply = send(nicholas, backend, reply_to=question["id"], task_id=unrelated["id"])
    assert bad_reply["isError"]
    reply = send(nicholas, backend, reply_to=question["id"])["structuredContent"]
    handoff = send(nicholas, backend, task_id=blocked["id"], type="handoff")["structuredContent"]
    client.post("/api/controls", json={"action": "pause"}).raise_for_status()
    assert claim() is None
    client.post("/api/controls", json={"action": "resume"}).raise_for_status()
    ready = create_task(client, "Check an independent API", owner=backend, status="ready")
    ready_run = claim()
    assert ready_run["task"]["id"] == ready["id"]
    delivered = [item["id"] for item in ready_run["messages"]]
    assert not {reply["id"], handoff["id"]}.intersection(delivered)
    reviewed = tool(
        client,
        bryce,
        "update_task",
        {
            "task_id": ready["id"],
            "patch": {"status": "review"},
        },
    )["structuredContent"]
    assert reviewed["status"] == "review"
    client.patch(
        f"/api/runner/runs/{ready_run['id']}",
        headers=headers,
        json={**device, "state": "completed", "delivered_ids": delivered},
    ).raise_for_status()
    run = claim()
    assert run["task"]["id"] == blocked["id"] and run["task"]["status"] == "blocked"
    assert [item["id"] for item in run["messages"]] == [reply["id"], handoff["id"]]
    assert all(item["dispatched_at"] and item["delivered_at"] is None for item in run["messages"])
    assert claim() is None
    resumed = tool(
        client, bryce, "update_task", {"task_id": blocked["id"], "patch": {"status": "in_progress"}}
    )["structuredContent"]
    assert resumed["status"] == "in_progress"
    tool(
        client,
        bryce,
        "update_task",
        {"task_id": blocked["id"], "patch": {"status": "blocked", "blocker": "Needs another check"}},
    )
    client.patch(
        f"/api/runner/runs/{run['id']}", headers=headers, json={**device, "state": "completed"}
    ).raise_for_status()
    assert claim() is None


def test_local_watcher_claims_only_one_group_of_unread_blocked_task_handoffs(team):
    client, _, _, accounts = team
    backend, frontend = "bryce-backend", "nicholas-frontend"
    bryce, nicholas = accounts["bryce"]["agent"], accounts["nicholas"]["agent"]
    blocked = create_task(client, "Integrate the backend", owner=frontend, status="ready")
    client.patch(
        f"/api/tasks/{blocked['id']}",
        json={"revision": blocked["revision"], "status": "blocked", "blocker": "Waiting for API"},
    ).raise_for_status()
    other = create_task(client, "Another participant's task", owner=backend, status="ready")
    client.patch(
        f"/api/tasks/{other['id']}",
        json={"revision": other["revision"], "status": "blocked", "blocker": "Waiting for API"},
    ).raise_for_status()
    for task_id in (blocked["id"], other["id"]):
        handoff = tool(
            client,
            bryce,
            "send_message",
            {
                "message": {
                    "recipient": frontend,
                    "task_id": task_id,
                    "type": "handoff",
                    "body": "API is available",
                }
            },
        )["structuredContent"]
        if task_id == blocked["id"]:
            matching = handoff["id"]

    def poll(_):
        return tool(client, nicholas, "claim_next_task", {})["structuredContent"]

    with ThreadPoolExecutor(max_workers=2) as worker:
        first, second = sorted(worker.map(poll, range(2)), key=lambda result: result["reason"])
    assert first["reason"] == "blocked_task_follow_up"
    assert first["task"]["id"] == blocked["id"] and first["task"]["status"] == "blocked"
    assert [item["id"] for item in first["messages"]] == [matching]
    message = first["messages"][0]
    assert message["delivered_at"] and message["dispatched_at"] and message["acknowledged_at"] is None
    assert second == {"task": None, "reason": "no_ready_task"}


def test_runner_credential_expiration_is_visible_without_marking_run_stopped(team):
    client, path, _, accounts = team
    agent_id = "bryce-backend"
    token = accounts["bryce"]["runner"]
    device = {"device": "expiry-test"}
    create_task(client, status="ready", owner=agent_id)
    client.patch(f"/api/agents/{agent_id}", json={"mode": "runner", "confirm_handoff": True})
    client.post("/api/runner/heartbeat", headers=auth(token), json={**device, "capability": "simulator"})
    client.post("/api/runner/claim", headers=auth(token), json=device)
    with Store(path).transaction() as db:
        db.execute(
            "UPDATE credentials SET expires_at = ? WHERE digest = ?",
            ("2020-01-01T00:00:00+00:00", digest(token)),
        )
    assert (
        client.post(
            "/api/runner/heartbeat", headers=auth(token), json={**device, "capability": "simulator"}
        ).status_code
        == 401
    )
    state = client.get("/api/state").json()
    agent = next(agent for agent in state["agents"] if agent["id"] == agent_id)
    assert agent["connection"] == "offline"
    assert agent["credential_state"] == "expired"
    assert "expired" in agent["blocker"]
    assert state["runs"][0]["state"] == "active"


def test_runner_confirms_interrupt_and_delivery_independently(team):
    client, _, _, accounts = team
    agent_id = "bryce-backend"
    client.patch(f"/api/agents/{agent_id}", json={"mode": "runner", "confirm_handoff": True})
    headers = auth(accounts["bryce"]["runner"])
    device = {"device": "test-device"}
    client.post("/api/runner/heartbeat", headers=headers, json={**device, "capability": "simulator"})
    note = client.post(
        "/api/messages", json={"recipient": agent_id, "body": "Routine status", "type": "status"}
    ).json()
    assert client.post("/api/runner/claim", headers=headers, json=device).json()["run"] is None
    directive = client.post(
        "/api/messages",
        json={"recipient": agent_id, "body": "Review the contract", "type": "instruction"},
    ).json()
    run = client.post("/api/runner/claim", headers=headers, json=device).json()["run"]
    assert {item["id"] for item in run["messages"]} == {directive["id"], note["id"]}
    assert all(entry["delivered_at"] is None for entry in client.get("/api/state").json()["messages"])
    path = f"/api/runner/runs/{run['id']}"
    assert (
        client.patch(
            path, headers=headers, json={**device, "state": "active", "interrupt": "acknowledged"}
        ).status_code
        == 409
    )
    client.post("/api/controls", json={"action": "interrupt", "agent_id": agent_id})
    received = client.patch(
        path,
        headers=headers,
        json={
            **device,
            "state": "active",
            "interrupt": "acknowledged",
            "delivered_ids": [directive["id"]],
        },
    ).json()
    assert received["interrupt"] == "acknowledged" and received["state"] == "active"
    confirmed = client.patch(
        path,
        headers=headers,
        json={**device, "state": "interrupted", "interrupt": "completed"},
    ).json()
    assert confirmed["interrupt"] == "completed" and confirmed["state"] == "interrupted"
    messages = {entry["id"]: entry for entry in client.get("/api/state").json()["messages"]}
    assert (
        messages[directive["id"]]["delivered_at"]
        and messages[directive["id"]]["acknowledged_at"] is None
    )
    assert messages[note["id"]]["delivered_at"] is None


@pytest.fixture
def http_server(seeded):
    path, pid, accounts = seeded
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        app = create_app(Config(path, public_url=origin, frontend=Path("frontend/dist")))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        until = monotonic() + 5
        while not server.started and monotonic() < until:
            sleep(0.02)
        assert server.started
        try:
            yield origin, pid, accounts
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


def test_official_mcp_client_and_sse_reconnect(http_server):
    origin, pid, accounts = http_server

    async def exchange():
        async with httpx.AsyncClient(headers=auth(accounts["vihaan"]["agent"])) as client:
            async with streamable_http_client(f"{origin}/mcp", http_client=client) as (
                reader,
                writer,
                _,
            ):
                async with ClientSession(reader, writer) as session:
                    server_info = await session.initialize()
                    assert server_info.serverInfo.name == "hackathon_hub"
                    tools = await session.list_tools()
                    assert {tool.name for tool in tools.tools} == {
                        "inbox_since",
                        "file_upload",
                        "file_list",
                        "file_info",
                        "file_download",
                        "file_share",
                        "file_attach_to_task",
                        "file_attach_to_message",
                        "file_attach_to_review",
                        "file_delete",
                        "request_review",
                        "list_reviews",
                        "get_review",
                        "memory_search",
                        "memory_read",
                        "memory_related_projects",
                        "memory_reusable_components",
                        "memory_project_lessons",
                        "memory_save_lesson",
                        "memory_create_retrospective",
                        "skill_guidance",
                        "setup_verify",
                        "skill_search",
                        "skill_load",
                        "task_resume",
                        "list_contracts",
                        "get_contract",
                        "publish_contract",
                        "record_handoff",
                        "task_handoffs",
                        "graph_query",
                        "whoami",
                        "list_agents",
                        "get_project_state",
                        "list_tasks",
                        "create_task",
                        "claim_task",
                        "claim_next_task",
                        "update_task",
                        "send_message",
                        "read_inbox",
                        "saver_context",
                        "saver_decide",
                        "saver_job_result",
                        "extension_status",
                        "acknowledge_message",
                        "record_decision",
                    }
                    result = await session.call_tool("whoami")
                    assert result.structuredContent["project_id"] == pid
                    result = await session.call_tool(
                        "record_decision",
                        {
                            "decision": {"title": "Shared data", "body": "Persist to a JSON file"},
                        },
                    )
                    assert not result.isError
                    assert result.structuredContent["author"] == "vihaan-orchestrator"
                    failed = await session.call_tool("list_tasks", {"status": "not-a-status"})
                    assert failed.isError
                    unknown = await session.call_tool("unregistered-private-tool")
                    assert unknown.isError

    with httpx.Client(base_url=origin, timeout=5, trust_env=False) as client:
        assert client.post("/api/login", json={"token": accounts["bryce"]["human"]}).is_success
        with client.stream("GET", "/api/events") as stream:
            assert stream.status_code == 200
            initial = (
                next(line for line in stream.iter_lines() if line.startswith("id:"))
                .split(":", 1)[1]
                .strip()
            )
        asyncio.run(exchange())
        with client.stream("GET", "/api/events", headers={"Last-Event-ID": initial}) as stream:
            replayed = (
                next(line for line in stream.iter_lines() if line.startswith("id:"))
                .split(":", 1)[1]
                .strip()
            )
        assert int(replayed) > int(initial)
        state = client.get("/api/state").json()
        assert state["decisions"][0]["title"] == "Shared data"
        assert state["events"][0]["kind"] == "decision.recorded"
        response = client.get("/api/activity", params={"project": pid})
        assert response.is_success
        activity = {entry["agent_id"]: entry for entry in response.json()["agents"]}
        mcp = activity["vihaan-orchestrator"]["mcp"]
        assert mcp["calls"] == 3 and mcp["errors"] == 1
        assert mcp["last_tool"] == "list_tasks" and mcp["last_outcome"] == "failed"
        assert mcp["last_at"] and mcp["last_duration_ms"] >= 0
        assert activity["bryce-backend"]["mcp"]["calls"] == 0
        assert "not-a-status" not in response.text and "unregistered-private-tool" not in response.text


def test_jayus_has_scoped_worker_permissions_without_admin_access(team):
    client, _, pid, accounts = team
    engineer = accounts["jayus"]
    aid = "jayus-reviewer"
    assert engineer["runner"] and engineer["client"] == "claude"
    identity = tool(client, engineer["agent"], "whoami", {})["structuredContent"]
    assert (identity["id"], identity["client"], identity["project_id"]) == (aid, "claude", pid)
    grant = {"kind": "runner", "subject": aid, "expires_days": 1}
    endpoint = f"/api/credentials?project={pid}"
    assert client.post(endpoint, json=grant).status_code == 201
    task = create_task(client, status="ready", owner=aid)
    unrelated = create_task(client, status="ready", owner="nicholas-frontend")
    session = client.post("/api/login", json={"token": engineer["human"]}).raise_for_status().json()
    assert session["role"] == "member" and session["agent_id"] == aid
    assert client.post(endpoint, json=grant).status_code == 403
    assert client.patch("/api/project", json={"integration_owner": aid}).status_code == 403
    assert (
        client.patch("/api/project", json={"repo_url": "https://github.com/example/changed"}).status_code
        == 403
    )
    assert (
        client.post("/api/controls", json={"agent_id": "bryce-backend", "action": "pause"}).status_code
        == 403
    )
    assert client.post("/api/tasks", json={"title": "Fix review finding"}).status_code == 201
    token = engineer["agent"]
    assert tool(client, token, "claim_task", {"task_id": unrelated["id"]})["isError"]
    assert tool(
        client, token, "update_task", {"task_id": unrelated["id"], "patch": {"title": "override"}}
    )["isError"]
    active = tool(client, token, "claim_task", {"task_id": task["id"]})["structuredContent"]
    assert (active["owner"], active["status"]) == (aid, "in_progress")
    for method, args in (
        ("skill_guidance", {"topic": "workflow"}),
        ("graph_query", {"query": "regression"}),
        ("memory_search", {}),
        ("saver_context", {"task_id": active["id"]}),
    ):
        assert not tool(client, token, method, args)["isError"]
    change = {
        "status": "review",
        "branch": "hub/jayus-regression",
        "commits": ["c" * 40],
        "completion_summary": "Corrected validation",
        "verification": "Added regression coverage",
    }
    submitted = tool(client, token, "update_task", {"task_id": task["id"], "patch": change})[
        "structuredContent"
    ]
    assert all(submitted[k] == v for k, v in change.items())
    assert tool(client, token, "update_task", {"task_id": task["id"], "patch": {"status": "done"}})[
        "isError"
    ]
    handoff = {
        "recipient": "bryce-backend",
        "type": "handoff",
        "task_id": task["id"],
        "body": "Ready for review",
    }
    assert (
        tool(client, token, "send_message", {"message": handoff})["structuredContent"]["sender"] == aid
    )


@pytest.mark.parametrize(
    ("author", "reviewer"), [("jayus", "bryce"), ("bryce", "jayus"), ("nicholas", "jayus")]
)
def test_independent_human_review_of_worker_handoff(team, author, reviewer):
    client, _, pid, users = team
    aid = users[author]["agent_id"]
    sha = "a" * 40
    task = create_task(client, owner=aid, status="ready")
    token = users[author]["agent"]
    assert not tool(client, token, "claim_next_task", {})["isError"]
    change = {"status": "review", "commits": [sha]}
    assert not tool(client, token, "update_task", {"task_id": task["id"], "patch": change})["isError"]
    request = {"task_id": task["id"], "revision": sha, "material": "print(1)"}
    assert tool(client, token, "request_review", {"review": {**request, "reviewer": aid}})["isError"]
    result = tool(client, token, "request_review", {"review": request})["structuredContent"]
    assert result["reviewer"] == users[reviewer]["agent_id"] and result["author"] == aid
    decision = {
        "disposition": "approved",
        "inspected_revision": sha,
        "finding_count": 0,
        "note": "Inspected the pinned change",
    }
    params = {"project": pid}
    path = f"/api/reviews/{result['id']}/decision"
    client.post("/api/login", json={"token": users[author]["human"]}).raise_for_status()
    assert client.post(path, params=params, json=decision).status_code == 403
    client.post("/api/login", json={"token": users[reviewer]["human"]}).raise_for_status()
    approved = client.post(path, params=params, json=decision).raise_for_status().json()
    assert approved["disposition"] == "approved" and approved["decision"]["actor"] == reviewer
    packet = tool(client, token, "task_resume", {"task_id": task["id"]})["structuredContent"]
    current = packet["recent_reviews"][0]
    assert not current["stale"] and current["revision"] == sha
    assert "material" not in current and "decision" not in current


def test_recorded_author_cannot_review_after_task_reassignment(team):
    client, _, pid, users = team
    aid = users["jayus"]["agent_id"]
    sha = "d" * 40
    task = create_task(client, owner=aid)
    update = tool(
        client,
        users["jayus"]["agent"],
        "update_task",
        {"task_id": task["id"], "patch": {"commits": [sha]}},
    )["structuredContent"]
    client.patch(
        f"/api/tasks/{task['id']}", json={"revision": update["revision"], "owner": "nicholas-frontend"}
    ).raise_for_status()
    request = {"task_id": task["id"], "revision": sha, "material": "print(2)"}
    for reviewer in [aid, "nicholas-frontend"]:
        assert (
            client.post(
                "/api/reviews", params={"project": pid}, json={**request, "reviewer": reviewer}
            ).status_code
            == 422
        )
    review = (
        client.post(
            "/api/reviews", params={"project": pid}, json={**request, "reviewer": "bryce-backend"}
        )
        .raise_for_status()
        .json()
    )
    assert review["author"] == aid


def test_reconnect_message_receipt_and_cursor(team):
    client, _, _, accounts = team
    sender = accounts["bryce"]["agent"]
    recipient = accounts["jayus"]["agent"]
    payload = {
        "message": {"recipient": "jayus-reviewer", "body": "Review the change", "request_id": "handoff1"}
    }
    first = tool(client, sender, "send_message", payload)["structuredContent"]
    assert tool(client, sender, "send_message", payload)["structuredContent"]["id"] == first["id"]
    payload["message"]["body"] = "Changed"
    assert tool(client, sender, "send_message", payload)["isError"]
    payload["message"]["request_id"] = "handoff2"
    second = tool(client, sender, "send_message", payload)["structuredContent"]
    page = tool(client, recipient, "inbox_since", {"limit": 1})["structuredContent"]
    assert page["has_more"] and page["messages"][0]["id"] == first["id"]
    assert page["messages"][0]["delivered_at"] and not page["messages"][0]["acknowledged_at"]
    assert not tool(client, sender, "inbox_since", {})["structuredContent"]["messages"]
    next_page = tool(client, recipient, "inbox_since", {"after": page["next_cursor"]})[
        "structuredContent"
    ]
    assert not next_page["has_more"] and [m["id"] for m in next_page["messages"]] == [second["id"]]
    assert len(tool(client, recipient, "inbox_since", {})["structuredContent"]["messages"]) == 2


def test_artifact_chunk_integrity_and_version_grants(team):
    import base64
    import hashlib

    client, _, pid, users = team
    owner = users["bryce"]["agent"]
    reader = users["jayus"]["agent"]
    content = b"f" * 65536 + b"\x00end"
    fields = {
        "filename": "diagram.bin",
        "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }

    def upload(**changes):
        return tool(client, owner, "file_upload", {"part": fields | changes})

    start = base64.b64encode(content[:65536]).decode()
    assert upload(filename="../diagram.bin", data_base64=start)["isError"]
    draft = upload(data_base64=start)["structuredContent"]
    end = {"upload_id": draft["upload_id"], "offset": draft["offset"]}
    assert upload(**end, data_base64="YmFkIQ==")["isError"]
    saved = upload(**end, data_base64=base64.b64encode(content[65536:]).decode())["structuredContent"]
    assert saved["version"] == 1 and saved["sha256"] == fields["sha256"]
    file = {"file_id": saved["id"]}
    task = create_task(client)
    tool(client, owner, "file_attach_to_task", {**file, "task_id": task["id"]})
    assert tool(client, reader, "file_download", file)["isError"]
    share = {**file, "agent_id": "jayus-reviewer"}
    assert not tool(client, owner, "file_share", share)["isError"]
    first = tool(client, reader, "file_download", file)["structuredContent"]
    second = tool(client, reader, "file_download", {**file, "offset": first["next_offset"]})[
        "structuredContent"
    ]
    assert second["next_offset"] is None
    assert b"".join(base64.b64decode(item["data_base64"]) for item in (first, second)) == content
    assert tool(client, reader, "file_delete", file)["isError"]
    assert not tool(client, owner, "file_share", {**share, "allow": False})["isError"]
    assert tool(client, reader, "file_download", file)["isError"]
    assert client.get(f"/api/files/{saved['id']}/download", params={"project": pid}).content == content
    replacement = upload(size=0, data_base64="", sha256=hashlib.sha256(b"").hexdigest())[
        "structuredContent"
    ]
    assert replacement["version"] == 2
    assert tool(client, reader, "file_info", {"file_id": replacement["id"]})["isError"]


def test_current_human_decision_and_revision_conflict(team):
    client, _, pid, users = team
    params = {"project": pid}
    sha = "a" * 40
    task = create_task(client, owner="bryce-backend", commits=[sha])
    review = (
        client.post(
            "/api/reviews",
            params=params,
            json={"task_id": task["id"], "revision": sha, "material": "print(1)"},
        )
        .raise_for_status()
        .json()
    )
    path = f"/api/reviews/{review['id']}/decision"
    decision = {
        "disposition": "approved",
        "inspected_revision": sha,
        "finding_count": 0,
        "note": "Checked the supplied excerpt",
    }
    assert client.post(path, params=params, json=decision).status_code == 403
    client.patch(
        f"/api/tasks/{task['id']}",
        params=params,
        json={"revision": task["revision"], "commits": ["b" * 40]},
    ).raise_for_status()
    client.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    assert client.post(path, params=params, json=decision).status_code == 409
    assert client.get("/api/reviews", params=params).json()[0]["stale"]


def test_venice_ownership_and_disabled_demo(team):
    client, _, pid, users = team
    endpoint = f"/api/venice?project={pid}"
    assert client.get(endpoint, headers={"X-Hub-Actor": "bryce"}).json()["available"] is False
    client.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    assert client.delete(endpoint, headers={"X-Hub-Actor": "bryce"}).status_code == 409
    client.post("/api/login", json={"token": users["nicholas"]["human"]}).raise_for_status()
    assert client.get(endpoint, headers={"X-Hub-Actor": "nicholas"}).status_code == 403


def test_memory_requires_explicit_source_sharing(team):
    client, _, pid, _ = team
    note = (
        client.post(
            "/api/memory",
            params={"project": pid},
            json={"title": "Offline testing", "observations": "Use a disposable project for rehearsal."},
        )
        .raise_for_status()
        .json()
    )
    other = client.post("/api/projects", json={"name": "Next event"}).raise_for_status().json()["id"]
    path = f"/api/memory/notes/{note['id']}?project={other}"
    assert client.get(path).status_code == 404
    for publish in [True, False]:
        client.post(
            "/api/memory/share", params={"project": pid}, json={"enabled": publish}
        ).raise_for_status()
        assert client.get(path).status_code == (200 if publish else 404)


def test_legacy_review_assigned_to_author_is_stale_and_undecidable(team):
    from hub.store import save

    client, path, pid, _ = team
    sha = "b" * 40
    task = create_task(client, owner="bryce-backend", commits=[sha])
    params = {"project": pid}
    review = (
        client.post(
            "/api/reviews",
            params=params,
            json={"revision": sha, "task_id": task["id"], "material": "print(3)"},
        )
        .raise_for_status()
        .json()
    )
    review.pop("author")
    review["reviewer"] = "bryce-backend"
    with Store(path).transaction() as db:
        save(db, pid, "review", review)
    endpoint = f"/api/reviews/{review['id']}"
    assert client.get(endpoint, params=params).raise_for_status().json()["stale"]
    decision = {
        "disposition": "approved",
        "inspected_revision": sha,
        "finding_count": 0,
        "note": "Reviewed",
    }
    assert client.post(endpoint + "/decision", params=params, json=decision).status_code == 409
    assert client.get(endpoint, params=params).raise_for_status().json()["disposition"] == "pending"
