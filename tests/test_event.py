"""Isolated project event operations. No remote client, provider, Git or browser involved."""

import pytest
import test_backend as backend

from hub import event

seeded = backend.seeded
team = backend.team


@pytest.fixture
def workspace(team, monkeypatch):
    client, _, project, users = team
    clock = ["2027-01-23T10:00"]
    monkeypatch.setattr(event, "_clock", lambda: clock[0])

    def call(action="", actor="bryce", expected=200, **body):
        response = client.request(
            "GET" if not body else "PUT" if not action else "POST",
            "/api/event" + action,
            params={"project": project},
            json=body or None,
            headers={"X-Hub-Actor": actor},
        )
        assert response.status_code == expected, response.text
        return response.json()

    return client, project, users, clock, call


def activate(call):
    board = call()
    assert not board["status"]["enabled"]
    return call(
        revision=0, reason="Scope agreed", plan={**board["plan"], "enabled": True, "goal": "One path"}
    )


def test_plan_authority_and_optimistic_revision(workspace):
    client, _, users, _, call = workspace
    initial = call()["plan"]
    body = dict(revision=0, reason="Planning", plan=initial)
    call(expected=422, **(body | {"plan": initial | {"backup": initial["owner"]}}))
    call(expected=422, **(body | {"plan": initial | {"deadline": "08:00"}}))
    client.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    call(actor="jayus", expected=403, **body)
    call(expected=409, **body)
    client.post("/api/login", json={"token": users["vihaan"]["human"]}).raise_for_status()
    saved = call(actor="vihaan", **body)
    assert saved["revision"] == 1
    call(actor="vihaan", expected=409, **body)
    marked = call("/milestone", actor="vihaan", revision=1, time="08:30", completed=True)
    assert marked["completed"] == ["08:30"]


def test_timing_and_scoped_exception(workspace):
    client, _, _, clock, call = workspace
    task = backend.create_task(client, status="ready", kind="fix", owner="jayus-reviewer")
    board = activate(call)
    assert not board["status"]["frozen"]
    clock[0] = "2027-01-23T08:30"
    assert task["id"] in call()["restrictions"]
    path = "/api/tasks/" + task["id"]
    claim = {"revision": 1, "status": "in_progress"}
    assert client.patch(path, json=claim).status_code == 409
    clock[0] = "2027-01-23T15:30"
    assert call()["status"]["frozen"]
    assert client.patch(path, json=claim).status_code == 409
    detail = dict(task_id=task["id"], task_revision=1, grant=True, reason="Demo crash")
    permitted = call("/exception", revision=1, **detail)
    assert task["id"] not in permitted["restrictions"]
    assert client.patch(path, json=claim | {"scope": "New change"}).status_code == 409
    revoked = call("/exception", revision=2, **(detail | {"grant": False}))
    assert task["id"] in revoked["restrictions"]
    reopened = call("/freeze", revision=3, mode="resume", reason="Extended hacking")
    assert not reopened["status"]["frozen"]
    early = call("/freeze", revision=4, mode="freeze", reason="Demo locked")
    assert early["status"]["frozen"]
    call("/exception", revision=5, **detail)
    client.patch(path, json=claim).raise_for_status()
    call(revision=6, reason="Official cutoff", plan=board["plan"] | {"deadline": "15:00"})
    assert call()["status"]["closed"]
    call("/freeze", revision=7, mode="resume", reason="Too late", expected=409)


def test_release_tied_to_independent_human_approval(workspace):
    client, project, users, _, call = workspace
    activate(call)
    client.patch("/api/project", json={"repo_url": "https://github.com/example/demo"}).raise_for_status()
    task = backend.create_task(
        client,
        status="ready",
        owner="jayus-reviewer",
        review_required=True,
        acceptance_criteria="Verify the fix",
    )
    path = "/api/tasks/" + task["id"]
    client.patch(path, json={"revision": 1, "status": "in_progress"}).raise_for_status()
    sha = "a" * 40
    client.patch(
        path,
        json={
            "revision": 2,
            "status": "review",
            "branch": "feature/fix",
            "commits": [sha],
            "verification": "Unit test",
        },
    ).raise_for_status()
    params = {"project": project}
    review = (
        client.post(
            "/api/reviews",
            params=params,
            json={"task_id": task["id"], "revision": sha, "material": "diff"},
        )
        .raise_for_status()
        .json()
    )
    candidate = call()["queue"][0]
    assert candidate["owner"] == "bryce-backend" and candidate["blockers"]
    action = dict(
        revision=1,
        task_id=task["id"],
        review_id=review["id"],
        inspected_revision=sha,
        disposition="authorize",
        reason="Checked tests",
    )
    call("/release", expected=409, **action)
    client.post(
        "/api/reviews/" + review["id"] + "/decision",
        params=params,
        json={
            "disposition": "approved",
            "note": "Inspected diff",
            "inspected_revision": sha,
            "finding_count": 0,
        },
    ).raise_for_status()
    client.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    call("/release", expected=403, actor="jayus", **action)
    client.post("/api/login", json={"token": users["bryce"]["human"]}).raise_for_status()
    result = call("/release", **action)
    assert result["queue"][0]["decision"]["disposition"] == "authorize"
    client.patch(path, json={"revision": 3, "commits": ["b" * 40]}).raise_for_status()
    call("/release", expected=409, **(action | {"revision": 2}))
    assert not call()["queue"]


def test_offline_notes_require_auth_and_include_only_current_contract(workspace):
    client, pid, _, _, call = workspace
    task = backend.create_task(client, owner="bryce-backend")
    data = dict(
        title="Layout",
        summary="Team reference",
        fixture="older version",
        owner="bryce-backend",
        task_ids=[task["id"]],
    )

    def publish():
        return (
            client.post("/api/contracts", params={"project": pid}, json=data).raise_for_status().json()
        )

    data.update(expected_version=1, contract_id=publish()["contract_id"], fixture="replacement version")
    publish()
    assert "replacement version" not in str(call())
    notes = call("/offline")["notes"]
    assert "replacement version" in notes and "older version" not in notes
    client.cookies.clear()
    call("/offline", expected=401)
