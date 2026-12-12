import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hub.activity import RECENT_EVENT_LIMIT
from hub.app import Config, create_app
from hub.coordination import bootstrap, create_project
from hub.models import ProjectCreate
from hub.store import SCHEMA_VERSION, Store, authenticate, digest, redact, revoke

REPORT = "/api/activity/report"
CREDENTIAL = "/api/activity/credential"
BRYCE = "bryce-backend"
NICHOLAS = "nicholas-frontend"


@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path / "activity.sqlite3")
    store.initialize()
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Activity fixture", "Bryce", 30)
        other = create_project(db, "bryce", ProjectCreate(name="Other project"))
    users = {item["user_id"]: item for item in accounts}
    with TestClient(create_app(Config(store.path, public_url="http://testserver"))) as client:
        yield client, store, project["id"], other["id"], users


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def login(client, account):
    client.post("/api/login", json={"token": account["human"]}).raise_for_status()


def issue_for(client, project, agent):
    response = client.post(CREDENTIAL, params={"project": project}, json={"agent_id": agent})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def observe(client, project, agent):
    response = client.get("/api/activity", params={"project": project})
    response.raise_for_status()
    assert response.json()["project_id"] == project
    return next(item for item in response.json()["agents"] if item["agent_id"] == agent)


@pytest.mark.parametrize(("name", "source"), [("bryce", "codex"), ("jayus", "claude")])
def test_native_turn_presence_never_changes_mcp_or_runner_status(hub, name, source):
    client, store, project, _, users = hub
    login(client, users[name])
    aid = users[name]["agent_id"]
    token = issue_for(client, project, aid)["token"]
    headers = auth(token)

    def state():
        agents = (
            client.get("/api/state", params={"project": project}).raise_for_status().json()["agents"]
        )
        return next(row for row in agents if row["id"] == aid)

    def submit(batch, kind):
        response = client.post(
            REPORT,
            headers=headers,
            json={"source": source, "batch_id": batch, "events": [{"kind": kind}]},
        )
        response.raise_for_status()

    assert state()["native_activity"]["state"] == "unseen"
    submit("presence-one", "session_started")
    assert state()["native_activity"]["state"] == "session"
    submit("presence-two", "turn_started")
    agent = state()
    assert agent["native_activity"]["state"] == "working"
    assert agent["native_activity"]["since"] and not agent["mcp_last_seen"]
    assert agent["connection"] == "manual" and not agent["last_seen"]
    with store.transaction() as db:
        db.execute(
            "UPDATE activity_totals SET last_reported_at = ? WHERE project_id = ? AND agent_id = ?",
            ("2020-01-01T00:00:00+00:00", project, aid),
        )
    assert state()["native_activity"]["state"] == "stale"
    submit("presence-three", "turn_finished")
    assert state()["native_activity"]["state"] == "idle"


def test_launcher_is_an_authenticated_download(hub):
    client, _, _, _, users = hub
    route = "/api/activity/launcher"
    assert client.get(route).status_code == 401
    login(client, users["bryce"])
    response = client.get(route)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == 'attachment; filename="activity_client.py"'
    script = Path(__file__).resolve().parents[1] / "hub" / "activity_client.py"
    assert response.content == script.read_bytes()


def test_credentials_are_participant_owned_project_scoped_and_revocable(hub):
    client, store, project, other, users = hub
    assert client.get("/api/activity").status_code == 401
    login(client, users["bryce"])
    assert (
        client.post(CREDENTIAL, params={"project": project}, json={"agent_id": NICHOLAS}).status_code
        == 403
    )
    assert observe(client, project, BRYCE)["credential_enabled"] is False
    assert observe(client, project, NICHOLAS)["credential_enabled"] is None

    first = issue_for(client, project, BRYCE)
    token = first["token"]
    assert redact(token) == "[redacted]"
    with store.read() as db:
        assert db.execute("SELECT digest FROM activity_credentials").fetchone()[0] == digest(token)
    observed = observe(client, project, BRYCE)
    assert observed["credential_enabled"] is True
    assert observed["credential_expires_at"] == first["expires_at"]
    assert token not in str(observed)
    assert observe(client, other, BRYCE)["credential_enabled"] is False
    assert client.get("/mcp", headers=auth(token)).status_code == 401
    assert client.post("/api/login", json={"token": token}).status_code == 401

    payload = {"source": "codex", "batch_id": "batch-one", "usage": {"input_tokens": 7}}
    for unrelated in ("human", "runner", "agent"):
        assert (
            client.post(REPORT, headers=auth(users["bryce"][unrelated]), json=payload).status_code == 401
        )
    assert client.post(REPORT, json=payload).status_code == 401
    assert client.post(REPORT, headers=auth(token), json=payload).status_code == 200
    assert observe(client, other, BRYCE)["usage"]["input_tokens"] is None
    assert observe(client, project, BRYCE)["usage"]["input_tokens"] == 7
    assert (
        client.post(REPORT, headers=auth(token), json={**payload, "source": "claude"}).status_code == 403
    )

    rotated = issue_for(client, project, BRYCE)["token"]
    assert rotated != token
    assert client.post(REPORT, headers=auth(token), json=payload).status_code == 401
    assert client.post(REPORT, headers=auth(rotated), json=payload).json()["duplicate"]
    login(client, users["nicholas"])
    assert (
        client.request(
            "DELETE", CREDENTIAL, params={"project": project}, json={"agent_id": BRYCE}
        ).status_code
        == 403
    )
    assert observe(client, project, BRYCE)["credential_enabled"] is None
    assert observe(client, project, BRYCE)["usage"]["input_tokens"] == 7
    nicholas_token = issue_for(client, project, NICHOLAS)["token"]
    payload = {
        "source": "claude",
        "batch_id": "batch-one",
        "usage": {"input_tokens": 5, "cached_input_tokens": 2, "cache_write_tokens": 1},
    }
    assert client.post(REPORT, headers=auth(nicholas_token), json=payload).status_code == 200
    assert observe(client, project, NICHOLAS)["usage"]["input_tokens"] == 5
    assert client.request(
        "DELETE", CREDENTIAL, params={"project": project}, json={"agent_id": NICHOLAS}
    ).json() == {"revoked": True}
    assert client.post(REPORT, headers=auth(nicholas_token), json=payload).status_code == 401
    assert observe(client, project, NICHOLAS)["credential_enabled"] is False
    assert observe(client, project, NICHOLAS)["usage"]["input_tokens"] == 5

    with store.transaction() as db:
        revoke(db, "human", "bryce", None)
    assert (
        client.post(REPORT, headers=auth(rotated), json={**payload, "source": "codex"}).status_code
        == 401
    )


def test_activity_is_idempotent_for_concurrent_retries_and_keeps_null_counters(hub):
    client, store, project, _, users = hub
    login(client, users["bryce"])
    headers = auth(issue_for(client, project, BRYCE)["token"])
    payload = {
        "source": "codex",
        "batch_id": "shared",
        "usage": {
            "input_tokens": 12,
            "output_tokens": 3,
            "cached_input_tokens": 2,
            "reasoning_tokens": 0,
            "total_tokens": 15,
        },
        "events": [
            {"kind": "tool_started", "tool": "command"},
            {"kind": "tool_completed", "tool": "command", "duration_ms": 4.6},
        ],
    }
    with ThreadPoolExecutor(8) as pool:
        responses = list(
            pool.map(lambda _: client.post(REPORT, headers=headers, json=payload), range(8))
        )
    assert all(response.status_code == 200 for response in responses)
    assert sum(not response.json()["duplicate"] for response in responses) == 1
    assert (
        client.post(REPORT, headers=headers, json={**payload, "usage": {"input_tokens": 15}}).status_code
        == 409
    )
    record = observe(client, project, BRYCE)
    assert record["usage"] == {**payload["usage"], "cache_write_tokens": None}
    assert record["source"] == "codex"
    assert record["last_reported_at"] is not None
    events = record["events"]
    assert len(events) == 2
    assert [event["kind"] for event in events] == ["tool_completed", "tool_started"]
    assert events[0]["tool"] == "command"
    assert events[0]["duration_ms"] == 4.6
    assert events[1]["duration_ms"] is None
    assert datetime.fromisoformat(events[0]["at"]).utcoffset() == timedelta(0)

    with store.read() as db:
        assert db.execute("SELECT COUNT(*) FROM activity_batches").fetchone()[0] == 1
        assert (
            db.execute("SELECT COUNT(*) FROM events WHERE kind = 'activity.reported'").fetchone()[0] == 1
        )
    assert "activity.reported" not in client.get("/api/state").text

    usage_delta = {
        "source": "codex",
        "batch_id": "next",
        "usage": {"input_tokens": 1, "output_tokens": 4, "total_tokens": 5},
    }
    client.post(REPORT, headers=headers, json=usage_delta).raise_for_status()
    assert observe(client, project, BRYCE)["usage"] == {
        **payload["usage"],
        "cache_write_tokens": None,
        "input_tokens": 13,
        "output_tokens": 7,
        "total_tokens": 20,
    }


def test_activity_rejects_invalid_or_private_fields_and_bounds_recent_events(hub):
    client, store, project, _, users = hub
    login(client, users["bryce"])
    headers = auth(issue_for(client, project, BRYCE)["token"])
    batch = {"source": "codex", "batch_id": "first"}
    private = "sk-private_should_never_be_echoed"
    invalid_reports = [
        {},
        {"agent_id": NICHOLAS, "usage": {"input_tokens": 1}},
        {"usage": {"input_tokens": "-1"}},
        {"usage": {"input_tokens": -1}},
        {"usage": {"input_tokens": True}},
        {"usage": {"input_tokens": 1, private: "prompt"}},
        {"events": [{"kind": "tool_completed", "tool": private}]},
        {"events": [{"kind": "tool_completed", "detail": private}]},
        {"events": [{"kind": "tool_completed", "at": "2026-12-11T15:00:00"}]},
        {"events": [{"kind": "tool_completed", "at": "0001-01-01T00:00:01+02:00"}]},
        {
            "events": [
                {"kind": "tool_completed", "at": (datetime.now(UTC) + timedelta(hours=2)).isoformat()}
            ]
        },
        {"events": [{"kind": "turn_completed", "tool": "command"}]},
        {"events": [{"kind": "turn_completed", "duration_ms": -1}]},
        {"events": [{"kind": "turn_completed"}] * 51},
    ]
    for invalid in invalid_reports:
        response = client.post(REPORT, headers=headers, json={**batch, **invalid})
        assert response.status_code == 422
        assert private not in response.text

    for count in range(2):
        response = client.post(
            REPORT,
            headers=headers,
            json={**batch, "batch_id": f"batch-{count}", "events": [{"kind": "turn_completed"}] * 50},
        )
        assert response.status_code == 200
    record = observe(client, project, BRYCE)
    assert len(record["events"]) == RECENT_EVENT_LIMIT
    assert len({event["id"] for event in record["events"]}) == RECENT_EVENT_LIMIT
    assert not any(value is not None for value in record["usage"].values())
    with store.read() as db:
        assert db.execute("SELECT COUNT(*) FROM activity_batches").fetchone()[0] == 2


def test_v3_migration_preserves_coordinator_credentials_and_makes_private_backup(tmp_path):
    store = Store(tmp_path / "hub.sqlite3")
    store.initialize()
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Previous project", "Bryce", 30)
        db.execute("DROP TABLE activity_batches")
        db.execute("DROP TABLE activity_credentials")
        db.execute("DROP TABLE activity_totals")
        db.execute("PRAGMA user_version = 3")
    assert not store.ready()
    store.initialize()
    assert store.ready()
    backups = list(tmp_path.glob(f"hub.sqlite3.before-v3-to-v{SCHEMA_VERSION}-*.bak"))
    assert len(backups) == 1
    assert backups[0].stat().st_mode & 0o777 == 0o600
    with closing(sqlite3.connect(backups[0])) as original:
        assert original.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert original.execute("PRAGMA user_version").fetchone() == (3,)
        assert original.execute("SELECT id FROM projects").fetchone() == (project["id"],)
    with store.read() as db:
        for account in accounts:
            assert authenticate(db, account["agent"], "agent").project_id == project["id"]
            assert authenticate(db, account["runner"], "runner").id == account["agent_id"]
        assert db.execute("SELECT COUNT(*) FROM activity_totals").fetchone()[0] == 0
