"""Isolated checks for owner-scoped capacity reports. No provider requests."""

import json

import pytest
import test_backend as backend
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from hub.capacity import hold, register_http, unavailable
from hub.coordination import bootstrap, create_project
from hub.models import ProjectCreate
from hub.store import HubError, Store, authenticate, history

seeded = backend.seeded
team = backend.team
AID = "jayus-reviewer"
JAYUS = {"X-Hub-Actor": "jayus"}
ENDPOINT = "/api/capacity"
REPORT = dict(
    revision=0,
    availability="available",
    limits=[
        dict(scope="session", unit="messages", remaining=1, total=27),
        dict(scope="weekly", unit="percent", remaining=15),
        dict(
            scope="model",
            unit="requests",
            remaining=0,
            model="private-name",
            reset_at="2025-03-22T06:00:00-07:00",
        ),
    ],
)


@pytest.fixture
def records(tmp_path):
    store = Store(tmp_path / "capacity.sqlite3")
    store.initialize(demo=True)
    with store.transaction() as db:
        project, people = bootstrap(db, "Capacity", "Bryce", 1)
        credentials = {p["user_id"]: p["human"] for p in people}
        second = create_project(db, "bryce", ProjectCreate(name="Other"))
    app = FastAPI()

    @app.exception_handler(HubError)
    async def issue(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    def human(request: Request):
        with store.read() as db:
            return authenticate(db, credentials[request.headers.get("test-owner", "jayus")], "human")

    register_http(app, store, human)
    with TestClient(app, headers=JAYUS) as client:
        yield client, store, project["id"], second["id"]


def test_zero_holds_until_explicit_confirmation(records):
    client, store, pid, other = records
    params = {"project": pid}
    response = client.put(ENDPOINT, params=params, json=REPORT).raise_for_status().json()
    assert response["own"]["limits"][2]["reset_at"] == "2025-03-22T13:00:00Z"
    with store.read() as db:
        assert unavailable(db, pid, AID)
        assert not unavailable(db, other, AID)
        assert not unavailable(db, pid, "bryce-backend")
        assert "private-name" not in json.dumps(history(db, pid))
    assert client.put(ENDPOINT, params=params, json=REPORT).status_code == 409
    update = dict(revision=1, availability="available", limits=[])
    assert client.put(ENDPOINT, params=params, json=update).status_code == 409
    client.put(ENDPOINT, params=params, json={**update, "confirm_resumed": True}).raise_for_status()
    with store.read() as db:
        assert not unavailable(db, pid, AID)


def test_admin_cannot_read_or_set_teammates_limits(records):
    client, _, pid, _ = records
    params = {"project": pid}
    client.put(ENDPOINT, params=params, json=REPORT).raise_for_status()
    assert client.get(ENDPOINT, params=params, headers={"test-owner": "bryce"}).status_code == 409
    headers = {"test-owner": "bryce", "X-Hub-Actor": "bryce"}
    info = client.get(ENDPOINT, params=params, headers=headers).raise_for_status()
    assert "private-name" not in info.text
    assert info.json()["own"]["limits"] == []
    assert next(a for a in info.json()["team"] if a["id"] == AID) == dict(
        id=AID, availability="unavailable"
    )
    assert (
        client.put(ENDPOINT, params=params, headers=headers, json={**REPORT, "id": AID}).status_code
        == 422
    )


def test_runner_signal_survives_checklist_changes(records):
    client, store, pid, _ = records
    with store.transaction() as db:
        hold(db, pid, AID)
    params = {"project": pid}
    report = (
        client.put(ENDPOINT, params=params, json={"revision": 1, "checked": ["network"]})
        .raise_for_status()
        .json()
    )
    assert report["own"]["limited_at"] and report["own"]["checked"]["network"]
    assert report["own"]["reported_at"] is None
    with store.read() as db:
        assert unavailable(db, pid, AID)
    assert (
        client.put(ENDPOINT, params=params, json={"revision": 2, "checked": ["fake"]}).status_code == 422
    )
    client.put(
        ENDPOINT,
        params=params,
        json={"revision": 2, "availability": "available", "limits": [], "confirm_resumed": True},
    ).raise_for_status()
    with store.read() as db:
        assert not unavailable(db, pid, AID)


@pytest.mark.parametrize(
    "limit",
    [
        dict(scope="session", unit="percent", remaining=103),
        dict(scope="weekly", unit="requests", remaining=-1),
        dict(scope="model", unit="credits", remaining=2),
        dict(scope="weekly", unit="requests", remaining=4, total=2),
        dict(scope="weekly", unit="messages", reset_at="2027-01-23T16:00:00"),
    ],
)
def test_rejects_unusable_reports(records, limit):
    client, _, pid, _ = records
    assert (
        client.put(ENDPOINT, params={"project": pid}, json={**REPORT, "limits": [limit]}).status_code
        == 422
    )


def test_real_dashboard_report_blocks_new_mcp_claim_until_confirmed(team):
    client, _, pid, users = team
    task = backend.create_task(client, owner=AID, status="ready")
    params = {"project": pid}
    client.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    assert client.get(ENDPOINT, params=params).status_code == 409
    client.put(ENDPOINT, params=params, headers=JAYUS, json=REPORT).raise_for_status()
    snapshot = client.get("/api/state", params=params).raise_for_status()
    assert "private-name" not in snapshot.text
    blocked = snapshot.json()["tasks"][0]
    assert blocked["start_blockers"]
    agent = users["jayus"]["agent"]
    assert backend.tool(client, agent, "claim_task", {"task_id": task["id"]})["isError"]
    client.put(
        ENDPOINT,
        params=params,
        headers=JAYUS,
        json={"revision": 1, "availability": "available", "limits": [], "confirm_resumed": True},
    ).raise_for_status()
    assert not backend.tool(client, agent, "claim_task", {"task_id": task["id"]})["isError"]
