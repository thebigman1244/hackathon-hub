"""Isolated task orchestration and approval boundaries."""

import test_backend as base

seeded = base.seeded
team = base.team
BRYCE = "bryce-backend"
NICHOLAS = "nicholas-frontend"
JAYUS = "jayus-reviewer"


def update(client, item, **changes):
    return client.patch("/api/tasks/" + item["id"], json=dict(revision=item["revision"], **changes))


def test_hybrid_plans_shared_prerequisites_and_parallel_slices(team):
    client, _, pid, _ = team
    params = {"project": pid}
    brief = "Create the shared API contract\nBuild a search screen using the shared contract\nAdd export using the shared contract\nFinal integration"
    plan = (
        client.post(
            "/api/distribution/preview",
            params=params,
            json=dict(brief=brief, strategy="hybrid", agent_ids=[JAYUS, BRYCE, NICHOLAS]),
        )
        .raise_for_status()
        .json()["tasks"]
    )
    assert len({t["owner"] for t in plan[:3]}) == 3
    assert [t["after"] for t in plan] == [[], [0], [0], [0, 1, 2]]
    value = dict(brief=brief, strategy="hybrid", tasks=plan, request_id="graph")
    plan[0]["after"] = [3]
    assert client.post("/api/distribution", params=params, json=value).status_code == 409
    assert not client.get("/api/state").json()["tasks"]
    plan[0]["after"] = []
    result = (
        client.post("/api/distribution", params=params, json=value).raise_for_status().json()["tasks"]
    )
    assert result[1]["dependencies"] == [result[0]["id"]]
    assert result[3]["dependencies"] == [t["id"] for t in result[:3]]
    assert update(client, result[1], status="in_progress").status_code == 409
    assert len(client.get("/api/state").json()["tasks"]) == 4


def test_normalized_directory_claim_and_skip_blocked_work(team):
    client, _, _, accounts = team

    def create(aid, path, priority="normal"):
        return base.create_task(client, status="ready", owner=aid, paths=[path], priority=priority)

    assert (
        client.post(
            "/api/tasks", json={"title": "No traversal", "paths": ["src/../private"]}
        ).status_code
        == 422
    )
    parent = create(BRYCE, "src/Views/")
    child = create(NICHOLAS, "SRC/views/app.tsx", "urgent")
    other = create(NICHOLAS, "src/views2/app.tsx")
    update(client, parent, status="in_progress").raise_for_status()
    assert update(client, child, status="in_progress").status_code == 409
    eligible = base.tool(client, accounts["nicholas"]["agent"], "claim_next_task", {})[
        "structuredContent"
    ]
    assert eligible["task"]["id"] == other["id"]
    assert update(client, eligible["task"], paths=["src"]).status_code == 409


def test_transfer_requires_checkpoint_and_authorized_human(team):
    client, _, _, users = team
    item = base.create_task(client, owner=JAYUS, status="ready")
    assert update(client, item, owner=BRYCE).status_code == 422
    changes = dict(
        owner=BRYCE,
        reassign_reason="Session exhausted",
        reassign_snapshot="file_123, checkout state and uncommitted patch",
    )
    client.post("/api/login", json={"token": users["nicholas"]["human"]}).raise_for_status()
    assert update(client, item, **changes).status_code == 403
    client.post("/api/login", json={"token": users["vihaan"]["human"]}).raise_for_status()
    result = update(client, item, **changes).raise_for_status().json()
    history = result["reassignments"][-1]
    assert history["previous_owner"] == JAYUS and history["new_owner"] == BRYCE
    assert history["by"] == "vihaan" and history["snapshot"] == changes["reassign_snapshot"]


def test_approved_review_survives_acceptance_but_not_substitution(team):
    client, _, pid, _ = team
    sha = "a" * 40
    item = base.create_task(
        client,
        owner=JAYUS,
        status="ready",
        review_required=True,
        acceptance_criteria="Retry once",
        branch="task/retry",
        paths=["server.py"],
        interface_version="v1",
    )
    active = update(client, item, status="in_progress").raise_for_status().json()
    handoff = (
        update(
            client,
            active,
            status="review",
            commits=[sha],
            verification="pytest passed",
            completion_summary="Retry logic added",
        )
        .raise_for_status()
        .json()
    )
    assert update(client, handoff, status="done").status_code == 409
    params = {"project": pid}
    review = (
        client.post(
            "/api/reviews",
            params=params,
            json=dict(task_id=item["id"], revision=sha, material="retry patch"),
        )
        .raise_for_status()
        .json()
    )
    assert review["reviewer"] == BRYCE and review["acceptance_criteria"] == "Retry once"
    endpoint = "/api/reviews/" + review["id"]
    client.post(
        endpoint + "/decision",
        params=params,
        json=dict(disposition="approved", note="Inspected", inspected_revision=sha, finding_count=0),
    ).raise_for_status()
    assert update(client, handoff, status="done", paths=["different.py"]).status_code == 409
    assert update(client, handoff, status="done", commits=["b" * 40]).status_code == 409
    update(client, handoff, status="done").raise_for_status()
    assert client.get(endpoint, params=params).raise_for_status().json()["stale"] is False


def test_task_instruction_waits_for_dependencies(team):
    client, _, _, users = team
    prereq = base.create_task(client, owner=JAYUS, status="ready")
    item = base.create_task(client, owner=BRYCE, status="ready", dependencies=[prereq["id"]])
    client.patch(
        f"/api/agents/{BRYCE}", json={"mode": "runner", "confirm_handoff": True}
    ).raise_for_status()
    headers = base.auth(users["bryce"]["runner"])
    device = {"device": "test-device"}
    client.post(
        "/api/runner/heartbeat", headers=headers, json={**device, "capability": "simulator"}
    ).raise_for_status()
    msg = (
        client.post(
            "/api/messages",
            json={
                "recipient": BRYCE,
                "type": "instruction",
                "body": "Start this task",
                "task_id": item["id"],
            },
        )
        .raise_for_status()
        .json()
    )

    def claim():
        return (
            client.post("/api/runner/claim", headers=headers, json=device)
            .raise_for_status()
            .json()["run"]
        )

    assert claim() is None
    for status in ("in_progress", "review", "done"):
        prereq = (
            update(
                client,
                prereq,
                status=status,
                completion_summary="Contract agreed",
                verification="Shared test passed",
            )
            .raise_for_status()
            .json()
        )
    run = claim()
    assert run["task_id"] == item["id"]
    assert [m["id"] for m in run["messages"]] == [msg["id"]]
