import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from hub.app import Config, create_app
from hub.coordination import bootstrap, create_project
from hub.jev_contract import NoulQuestion
from hub.models import ProjectCreate
from hub.saver import Saver, load_job, save_job
from hub.saver_context import Reference
from hub.store import SCHEMA_VERSION, Store, after, authenticate

PREFIX = "/api/extensions/v1"
QUESTION = {"check": {"type": "noul", "instructions": "Does the fixture say ready?"}}
PROFILE = {
    "protocol": "hh-extension/1",
    "device_id": "fixture_mac",
    "ready": True,
    "paused": False,
    "provider": "openrouter",
    "model": "typesafe/jev-1.14-20261014",
}


@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path / "fixture.sqlite3")
    store.initialize()
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Saver fixture", "Bryce", 30)
        other = create_project(db, "bryce", ProjectCreate(name="Other fixture"))
    users = {item["user_id"]: item for item in accounts}
    with TestClient(create_app(Config(store.path, public_url="http://testserver"))) as client:
        client.post("/api/login", json={"token": users["bryce"]["human"]}).raise_for_status()
        yield client, store, project["id"], other["id"], users


def mcp(client, token, tool, **arguments):
    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
    )
    result = response.raise_for_status().json()["result"]
    return result.get("structuredContent", result)


def authenticated_companion(client, project):
    client.patch("/api/saver", params={"project": project}, json={"enabled": True}).raise_for_status()
    response = client.post(
        "/api/credentials",
        params={"project": project},
        json={"kind": "extension", "subject": "saver-companion"},
    ).raise_for_status()
    headers = {"Authorization": "Bearer " + response.json()["token"]}
    registered = (
        client.post(PREFIX + "/register", headers=headers, json=PROFILE).raise_for_status().json()
    )
    assert registered["project_id"] == project
    return headers


def claim(client, headers):
    return (
        client.post(PREFIX + "/jobs/claim", headers=headers, json={"device_id": PROFILE["device_id"]})
        .raise_for_status()
        .json()["job"]
    )


def transition(client, headers, job, verb, **extras):
    return client.post(
        PREFIX + f"/jobs/{job['id']}/{verb}",
        headers=headers,
        json={"device_id": PROFILE["device_id"], "attempt_id": job["attempt_id"], **extras},
    )


def result(value):
    return {
        "status": "ok",
        "provider": "openrouter",
        "provider_request": True,
        "request_count": 1,
        "answers": {"check": {"type": "noul", "noul": value}},
        "usage": {"input_tokens": 20, "output_tokens": 4, "estimated_usd": 0.00000084},
    }


def expire(store, project, job_id):
    with store.transaction() as db:
        job = load_job(db, project, job_id)
        job["lease_until"] = after(-timedelta(seconds=1))
        save_job(db, job)


def test_attempt_recovery_and_cross_project_fencing(hub):
    client, store, project, other, users = hub
    bryce, nich = users["bryce"]["agent"], users["nicholas"]["agent"]
    agent_header = {"Authorization": f"Bearer {bryce}"}
    assert client.post(PREFIX + "/register", headers=agent_header, json=PROFILE).status_code == 401
    headers = authenticated_companion(client, project)
    other_headers = authenticated_companion(client, other)
    job_id = mcp(client, bryce, "saver_decide", questions=QUESTION, evidence="Ready.", wait_ms=0)[
        "job_id"
    ]
    assert mcp(client, nich, "saver_job_result", job_id=job_id)["isError"]
    assert claim(client, other_headers) is None

    lost = claim(client, headers)
    assert lost["id"] == job_id
    expire(store, project, job_id)
    uncertain = claim(client, headers)
    assert uncertain["attempt_id"] != lost["attempt_id"]
    assert not transition(client, headers, lost, "requested").json()["current"]
    assert transition(client, other_headers, uncertain, "requested").status_code == 404
    assert transition(client, headers, uncertain, "requested").json()["current"]
    expire(store, project, job_id)
    assert claim(client, headers) is None
    wait = mcp(client, bryce, "saver_job_result", job_id=job_id)
    assert wait["status"] == "unavailable" and wait["job_status"] == "uncertain"
    dashboard = client.get("/api/saver", params={"project": project}).json()
    assert dashboard["usage"]["uncertain"] == 1
    assert (
        client.post(f"/api/saver/jobs/{job_id}/retry", params={"project": project}).json()["status"]
        == "queued"
    )

    current = claim(client, headers)
    assert current["attempt_id"] != uncertain["attempt_id"]
    assert not transition(client, headers, uncertain, "result", result=result(0.1)).json()["current"]
    assert transition(client, headers, current, "requested").json()["current"]
    assert transition(client, headers, current, "result", result=result(0.98)).json()["current"]
    assert transition(client, headers, current, "result", result=result(0.98)).json()["current"]
    assert transition(client, headers, current, "result", result=result(0.9)).status_code == 409
    fetched = mcp(client, bryce, "saver_job_result", job_id=job_id)
    assert fetched["job_status"] == "result_delivered"
    assert fetched["answers"]["check"]["noul"] == 0.98
    assert client.get("/api/saver", params={"project": project}).json()["usage"]["requests"] == 2


def test_context_retains_required_fields_and_does_not_ack_messages(hub):
    client, _, project, _, users = hub
    bryce, nich = users["bryce"]["agent"], users["nicholas"]["agent"]
    acceptance = ("All required checks remain active. " * 80).strip()
    prerequisite = client.post("/api/tasks", json={"title": "Setup", "blocker": "Missing input"}).json()
    task = client.post(
        "/api/tasks",
        json={
            "title": "Small task",
            "acceptance_criteria": acceptance,
            "dependencies": [prerequisite["id"]],
        },
    ).json()
    visible = mcp(
        client,
        nich,
        "send_message",
        message={"recipient": "bryce-backend", "task_id": task["id"], "body": "Important"},
    )
    private = mcp(
        client,
        nich,
        "send_message",
        message={"recipient": "vihaan-orchestrator", "task_id": task["id"], "body": "Private"},
    )
    args = {"task_id": task["id"], "budget_chars": 1800}
    page = mcp(client, bryce, "saver_context", **args)
    assert not page["mandatory_complete"]
    first_cursor = page["cursor"]
    entries = list(page["records"])
    while page["cursor"]:
        page = mcp(client, bryce, "saver_context", **args, cursor=page["cursor"])
        entries.extend(page["records"])
    assert (
        "".join(row["value"] for row in entries if row["field"] == "acceptance_criteria") == acceptance
    )
    assert any(row["value"] == "Missing input" for row in entries)
    assert visible["id"] in {row["source"]["id"] for row in entries}
    assert private["id"] not in {row["source"]["id"] for row in entries}
    assert mcp(
        client, bryce, "saver_context", **args, expand=[{"kind": "message", "id": private["id"]}]
    )["isError"]
    assert all(
        row["acknowledged_at"] is None
        for row in client.get("/api/state", params={"project": project}).json()["messages"]
    )
    client.patch(
        f"/api/tasks/{task['id']}", json={"revision": task["revision"], "objective": "New"}
    ).raise_for_status()
    assert mcp(client, bryce, "saver_context", **args, cursor=first_cursor)["isError"]


def test_simultaneous_deduplication_and_revision_invalidates_cache_identity(hub):
    client, store, project, _, users = hub
    authenticated_companion(client, project)
    task = client.post(
        "/api/tasks", json={"title": "Decide readiness", "objective": "First revision"}
    ).json()
    with store.read() as db:
        actor = authenticate(db, users["bryce"]["agent"], "agent")
    saver = Saver(store)
    question = {"check": NoulQuestion.model_validate(QUESTION["check"])}
    ref = Reference(kind="task", id=task["id"])
    with ThreadPoolExecutor(max_workers=3) as pool:
        ids = list(
            pool.map(
                lambda index: saver.enqueue(actor, question, None, [ref], task["id"], f"test-{index}")[
                    "job_id"
                ],
                range(3),
            )
        )
    assert len(set(ids)) == 1
    assert saver.enqueue(actor, question, None, [ref], task["id"], "test-1")["job_id"] == ids[0]
    client.patch(
        f"/api/tasks/{task['id']}", json={"revision": task["revision"], "objective": "Second revision"}
    ).raise_for_status()
    assert saver.enqueue(actor, question, None, [ref], task["id"], "new-revision")["job_id"] != ids[0]
    with store.read() as db:
        rows = db.execute("SELECT cache_key FROM saver_jobs WHERE project_id=?", (project,)).fetchall()
    assert len({row["cache_key"] for row in rows}) == 2


def test_migration_backups_preserve_existing_project_and_agent_credential(tmp_path):
    store = Store(tmp_path / "migration.sqlite3")
    store.initialize()
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Stored fixture", "Bryce", 30)
        db.execute("DROP TABLE saver_keys")
        db.execute("DROP TABLE saver_attempts")
        db.execute("DROP TABLE saver_jobs")
        db.execute("DROP TABLE extension_credentials")
        db.execute("DROP TABLE activity_batches")
        db.execute("DROP TABLE activity_credentials")
        db.execute("DROP TABLE activity_totals")
        db.execute("PRAGMA user_version = 2")
    assert not store.ready()
    store.initialize()
    assert store.ready()
    backups = list(tmp_path.glob(f"migration.sqlite3.before-v2-to-v{SCHEMA_VERSION}-*.bak"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as original:
        assert original.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert original.execute("PRAGMA user_version").fetchone() == (2,)
        assert original.execute("SELECT id FROM projects").fetchone() == (project["id"],)
    credential = next(account["agent"] for account in accounts if account["user_id"] == "bryce")
    with store.read() as migrated:
        assert authenticate(migrated, credential, "agent").project_id == project["id"]


def test_jayus_can_queue_jev_decisions_without_exposing_them_to_other_agents(hub):
    client, _, project, _, users = hub
    headers = authenticated_companion(client, project)
    queued = mcp(
        client, users["jayus"]["agent"], "saver_decide", questions=QUESTION, evidence="Ready.", wait_ms=0
    )
    job_id = queued["job_id"]
    assert mcp(client, users["nicholas"]["agent"], "saver_job_result", job_id=job_id)["isError"]
    assert claim(client, headers)["id"] == job_id
