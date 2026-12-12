"""Disposable project coverage for immutable contracts and replay-safe handoffs."""

import test_backend as backend

from hub.contracts import compact
from hub.store import Store, entities

seeded = backend.seeded
team = backend.team


def test_contract_versions_and_targeted_notifications(team):
    c, path, pid, users = team
    p = {"project": pid}
    a = backend.create_task(c, owner="bryce-backend")
    b = backend.create_task(c, owner="nicholas-frontend")
    body = dict(
        owner=a["owner"],
        title="GET /tasks",
        task_ids=[a["id"], b["id"]],
        summary="Return task IDs",
        fixture='{"tasks":[]}',
    )
    first = c.post("/api/contracts", params=p, json=body).raise_for_status().json()
    assert first["notified"] == ["nicholas-frontend", "vihaan-orchestrator"]
    cid = first["contract_id"]
    patch = {
        **body,
        "contract_id": cid,
        "task_ids": [a["id"]],
        "expected_version": 1,
        "fixture": '{"tasks":["a"]}',
    }
    rejected = backend.tool(c, users["nicholas"]["agent"], "publish_contract", {"contract": patch})
    assert rejected["isError"]
    second = backend.tool(c, users["bryce"]["agent"], "publish_contract", {"contract": patch})[
        "structuredContent"
    ]
    assert second["version"] == 2 and second["sha256"] != first["sha256"]
    assert c.post("/api/contracts", params=p, json=patch).status_code == 409
    assert (
        c.get(f"/api/contracts/{cid}", params={**p, "version": 1}).json()["fixture"] == body["fixture"]
    )
    assert (
        backend.tool(c, users["nicholas"]["agent"], "get_contract", {"contract_id": cid})[
            "structuredContent"
        ]["fixture"]
        == patch["fixture"]
    )
    assert not c.get("/api/contracts", params={**p, "task_id": b["id"]}).json()["items"]
    listing = backend.tool(c, users["jayus"]["agent"], "list_contracts", {"task_id": a["id"]})[
        "structuredContent"
    ]
    assert len(listing["items"]) == 1 and "fixture" not in listing["items"][0]
    with Store(path).read() as db:
        assert sorted(m["recipient"] for m in entities(db, pid, "message")) == sorted(
            first["notified"] * 2
        )
        packet = compact(db, pid, a["id"])
        assert packet["contracts"][0]["version"] == 2 and "fixture" not in str(packet)
        assert not packet["handoff"]


def test_handoff_requires_current_owner_handles_offline_and_retries(team):
    c, path, pid, users = team
    p = {"project": pid}
    task = backend.create_task(c, owner="jayus-reviewer", branch="feature/cache", commits=["b" * 40])
    request = dict(
        request_id="first",
        task_id=task["id"],
        task_revision=task["revision"],
        recipient="bryce-backend",
        done="One unit test passes",
        changed="Cache entry",
        blocked="Expired entries persist",
        need="Decision on TTL",
        next="Review clock assumptions",
        offline=True,
        commit="b" * 40,
        escalate=True,
        reproduction="Advance one minute",
        attempts="Replaced time source",
    )
    assert c.post("/api/handoffs", params=p, json=request).status_code == 403
    c.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    for changes, status in [
        ({"commit": "a" * 40}, 409),
        ({"task_revision": 99}, 409),
        ({"attempts": None}, 422),
        ({"done": "bad\nline"}, 422),
        ({"recipient": "jayus-reviewer"}, 422),
    ]:
        assert c.post("/api/handoffs", params=p, json=request | changes).status_code == status
    first = c.post("/api/handoffs", params=p, json=request).raise_for_status().json()
    assert first["offline"] and first["commit"] == "b" * 40
    assert len(first["text"].splitlines()) == 5 and request["attempts"] in first["text"]
    assert c.post("/api/handoffs", params=p, json=request).json() == first
    assert (
        c.post("/api/handoffs", params=p, json=request | {"next": "Different request"}).status_code
        == 409
    )
    token = users["jayus"]["agent"]
    second = backend.tool(
        c, token, "record_handoff", {"handoff": request | {"request_id": "second", "next": "Confirm"}}
    )["structuredContent"]
    rows = backend.tool(c, token, "task_handoffs", {"task_id": task["id"], "limit": 1})[
        "structuredContent"
    ]
    assert rows["next_offset"] == 1 and rows["items"] == [second]
    with Store(path).read() as db:
        assert len(entities(db, pid, "message")) == 2
        assert compact(db, pid, task["id"])["handoff"] == second["text"]


def test_contract_scope_and_validation(team):
    c, path, pid, users = team
    task = backend.create_task(c, owner="bryce-backend")
    data = dict(
        title="Example", owner=task["owner"], task_ids=[task["id"]], summary="Read only", fixture="OK"
    )
    other = c.post("/api/projects", json={"name": "Separate"}).raise_for_status().json()["id"]
    assert c.post("/api/contracts", params={"project": other}, json=data).status_code == 404
    for bad in [
        {"task_ids": []},
        {"fixture": users["bryce"]["human"]},
        {"fixture": " "},
        {"task_ids": [task["id"]] * 2},
    ]:
        assert c.post("/api/contracts", params={"project": pid}, json=data | bad).status_code == 422
    with Store(path).read() as db:
        assert not entities(db, pid, "message")
