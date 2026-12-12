from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from hub.app import Config, create_app
from hub.coordination import bootstrap, create_project
from hub.models import ProjectCreate
from hub.store import Store, entities, entity, save

BACKEND = "bryce-backend"
FRONTEND = "nicholas-frontend"
PLANNER = "vihaan-orchestrator"

BRIEF = (
    "Build a login page with an email field and visible validation.\n"
    "Add an authentication endpoint that checks credentials and creates a session.\n"
    "Write an end-to-end test plan."
)


@pytest.fixture
def hub(tmp_path):
    store = Store(tmp_path / "fixture.sqlite3")
    store.initialize()
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Distribution fixture", "Bryce", 30)
        other = create_project(db, "bryce", ProjectCreate(name="Other fixture"))
        extra_agent = entity(db, other["id"], "agent", BACKEND) | {"id": "other-project-agent"}
        save(db, other["id"], "agent", extra_agent)
    users = {item["user_id"]: item for item in accounts}
    with TestClient(create_app(Config(store.path, public_url="http://testserver", demo=True))) as client:
        client.post("/api/login", json={"token": users["bryce"]["human"]}).raise_for_status()
        yield client, store, project["id"], other["id"], users


def plan(client, project_id, *, brief=BRIEF, agent_ids=(BACKEND, FRONTEND)):
    return client.post(
        "/api/distribution/preview",
        params={"project": project_id},
        json={"brief": brief, "agent_ids": agent_ids},
    )


def distribute(client, project_id, tasks, *, brief=BRIEF, request_id="fixture-distribution"):
    return client.post(
        "/api/distribution",
        params={"project": project_id},
        json={"brief": brief, "tasks": tasks, "request_id": request_id},
    )


def test_preview_matches_roles_and_commit_preserves_full_brief(hub):
    client, store, project_id, _, _ = hub
    preview = plan(client, project_id).raise_for_status().json()
    assert preview["method"] == "role_rules"
    assert any("verification" in note for note in preview["notes"])
    tasks = {task["owner"]: task for task in preview["tasks"]}
    assert tasks.keys() == {BACKEND, FRONTEND}
    assert tasks[FRONTEND]["objective"] == BRIEF.splitlines()[0]
    assert tasks[BACKEND]["objective"] == BRIEF.splitlines()[1]
    with store.read() as db:
        assert not entities(db, project_id, "task")
    proposed = [{**task, "title": f"Reviewed {task['title']}"} for task in preview["tasks"]]
    reply = distribute(client, project_id, proposed)
    assert reply.status_code == 201, reply.text
    saved = reply.json()["tasks"]
    assert {task["owner"] for task in saved} == {BACKEND, FRONTEND}
    assert all(task["status"] == "ready" and task["project_id"] == project_id for task in saved)
    assert all(task["title"].startswith("Reviewed ") and task["scope"].endswith(BRIEF) for task in saved)
    with store.read() as db:
        assert [task["id"] for task in entities(db, project_id, "task")] == [
            task["id"] for task in saved
        ]


def test_matching_uses_selected_roles_and_discloses_fallback(hub):
    client, _, project_id, _, _ = hub
    frontend_only = (
        plan(client, project_id, brief="Make the dashboard responsive.").raise_for_status().json()
    )
    assert [task["owner"] for task in frontend_only["tasks"]] == [FRONTEND]
    full_team = (
        plan(client, project_id, agent_ids=[BACKEND, FRONTEND, PLANNER]).raise_for_status().json()
    )
    assert {task["owner"] for task in full_team["tasks"]} == {BACKEND, FRONTEND, PLANNER}
    assert full_team["notes"] == []
    fallback = plan(client, project_id, brief="Fix it", agent_ids=[FRONTEND]).raise_for_status().json()
    assert [task["owner"] for task in fallback["tasks"]] == [FRONTEND]
    assert "No clear role match" in fallback["notes"][-1]


@pytest.mark.parametrize(
    ("brief", "owners"),
    [
        ("Write a login page for a website", {BACKEND, FRONTEND}),
        ("Design a login page mockup", {FRONTEND}),
        ("Create a frontend-only sign-in page with authentication styling", {FRONTEND}),
        ("Build a static landing page for my website", {FRONTEND}),
    ],
)
def test_login_work_intent_distinguishes_implementation_and_ui(hub, brief, owners):
    client, _, project_id, _, _ = hub
    response = plan(client, project_id, brief=brief).raise_for_status()
    assert {task["owner"] for task in response.json()["tasks"]} == owners


def test_commit_is_atomic_and_retries_do_not_queue_duplicates(hub):
    client, store, project_id, _, _ = hub
    assert plan(client, project_id, agent_ids=[FRONTEND, "other-project-agent"]).status_code == 422
    tasks = plan(client, project_id).raise_for_status().json()["tasks"]
    wrong_project = [{**tasks[1], "owner": "other-project-agent"}]
    assert distribute(client, project_id, tasks[:1] + wrong_project).status_code == 404
    assert distribute(client, project_id, [tasks[0], tasks[0]]).status_code == 422

    with store.read() as db:
        assert entities(db, project_id, "task") == []
        assert entities(db, project_id, "distribution") == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: distribute(client, project_id, tasks), range(2)))
    assert all(response.status_code == 201 for response in responses)
    assert responses[0].json()["tasks"] == responses[1].json()["tasks"]
    assert distribute(client, project_id, tasks, brief="Edited brief").status_code == 409
    with store.read() as db:
        assert len(entities(db, project_id, "task")) == 2
        assert len(entities(db, project_id, "distribution")) == 1


def test_commit_requires_human_login_and_retains_secret_redaction(hub):
    client, _, project_id, _, users = hub
    login_token = users["bryce"]["human"]
    secret = users["nicholas"]["agent"]
    brief = BRIEF + "\n" + secret
    response = plan(client, project_id, brief=brief).raise_for_status()
    assert secret not in response.text
    tasks = response.json()["tasks"]
    client.post("/api/logout").raise_for_status()
    assert plan(client, project_id).status_code == 401
    assert distribute(client, project_id, tasks, brief=brief).status_code == 401
    client.post("/api/login", json={"token": login_token}).raise_for_status()
    queued = distribute(client, project_id, tasks, brief=brief).raise_for_status()
    assert secret not in queued.text
    assert all(task["scope"].endswith("[redacted]") for task in queued.json()["tasks"])


def test_distributed_ready_task_can_start_the_registered_runner(hub):
    client, _, project_id, _, users = hub
    client.patch(
        f"/api/agents/{BACKEND}",
        params={"project": project_id},
        json={"mode": "runner", "confirm_handoff": True},
    ).raise_for_status()
    headers = {"Authorization": "Bearer " + users["bryce"]["runner"]}
    device = {"device": "local-simulator"}
    client.post(
        "/api/runner/heartbeat", headers=headers, json={**device, "capability": "simulator"}
    ).raise_for_status()
    assert (
        client.post("/api/runner/claim", headers=headers, json=device).raise_for_status().json()["run"]
        is None
    )
    tasks = plan(client, project_id).raise_for_status().json()["tasks"]
    queued = distribute(client, project_id, tasks).raise_for_status().json()["tasks"]
    run = client.post("/api/runner/claim", headers=headers, json=device).raise_for_status().json()["run"]
    assert run["task"]["id"] == next(task["id"] for task in queued if task["owner"] == BACKEND)
    assert run["task"]["status"] == "in_progress"
    assert (
        client.post("/api/runner/claim", headers=headers, json=device).raise_for_status().json()["run"]
        is None
    )


def test_vihaan_can_delegate_engineering_to_jayus_and_respect_pause(hub):
    client, _, pid, _, users = hub
    client.post("/api/login", json={"token": users["vihaan"]["human"]}).raise_for_status()
    engineer = "jayus-reviewer"
    brief = "Debug a regression and refactor the failing module."
    selected = [engineer, PLANNER, BACKEND, FRONTEND]
    tasks = plan(client, pid, brief=brief, agent_ids=selected).raise_for_status().json()["tasks"]
    assert any(task["owner"] == engineer for task in tasks)
    saved = distribute(client, pid, tasks, brief=brief).raise_for_status().json()["tasks"]
    assert any(task["owner"] == engineer and task["status"] == "ready" for task in saved)
    client.post("/api/login", json={"token": users["jayus"]["human"]}).raise_for_status()
    client.post(
        "/api/controls", params={"project": pid}, json={"agent_id": engineer, "action": "pause"}
    ).raise_for_status()
    assert plan(client, pid, brief=brief, agent_ids=[engineer]).status_code == 409
    other = plan(client, pid, brief=brief, agent_ids=[engineer, FRONTEND]).raise_for_status().json()
    assert {t["owner"] for t in other["tasks"]} == {FRONTEND}


def test_idle_worker_can_take_priority_over_busy_role_match(hub):
    client, _, pid, _, _ = hub
    engineer = "jayus-reviewer"
    selected = [BACKEND, engineer, PLANNER]
    brief = "Add an authentication endpoint."
    assert {
        task["owner"]
        for task in plan(client, pid, brief=brief, agent_ids=selected).raise_for_status().json()["tasks"]
    } == {BACKEND}
    client.post(
        "/api/tasks",
        params={"project": pid},
        json={"title": "Earlier assignment", "status": "ready", "owner": BACKEND},
    ).raise_for_status()
    fallback = plan(client, pid, brief=brief, agent_ids=selected).raise_for_status().json()
    assert {task["owner"] for task in fallback["tasks"]} == {engineer}
    assert plan(client, pid, brief=brief, agent_ids=[PLANNER]).status_code == 422
