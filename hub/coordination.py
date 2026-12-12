from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta

from . import capacity, workflow
from .mcp_activity import mcp_last_seen
from .membership import JAYUS, initial_agent, member
from .models import (
    AgentUpdate,
    CredentialCreate,
    DecisionCreate,
    MessageCreate,
    ProjectCreate,
    ProjectUpdate,
    TaskCreate,
    TaskUpdate,
)
from .store import (
    ROSTER,
    Actor,
    HubError,
    Store,
    after,
    age_ms,
    cursor,
    emit,
    entities,
    entity,
    history,
    issue,
    new_id,
    now,
    redact,
    save,
)

OPEN_RUN_STATES = {"active", "uncertain"}
WAITING_RUN_STATES = {"authentication_required", "rate_limited", "permission_required"}
MAX_RUN_MESSAGES = 12
PRIORITIES = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
NATIVE_LIFECYCLE = {
    "session_started": "session",
    "turn_started": "working",
    "session_ended": "idle",
    "turn_finished": "idle",
    "turn_completed": "idle",
    "turn_failed": "idle",
}
TASK_TRANSITIONS = {
    "backlog": {"ready", "cancelled"},
    "ready": {"backlog", "in_progress", "blocked", "cancelled"},
    "in_progress": {"blocked", "review", "ready"},
    "blocked": {"ready", "in_progress", "cancelled"},
    "review": {"done", "in_progress", "blocked"},
    "done": set(),
    "cancelled": set(),
}


def project_by_id(db, project_id: str) -> dict:
    row = db.execute("SELECT data FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is not None:
        return json.loads(row[0])
    raise HubError(404, "Project not found")


def list_projects(db) -> list[dict]:
    return [
        json.loads(row[0]) for row in db.execute("SELECT data FROM projects ORDER BY created_at, rowid")
    ]


def project_scope(db, actor: Actor, project_id: str | None) -> str:
    if actor.project_id:
        if project_id is not None and project_id != actor.project_id:
            raise HubError(403, "Credential belongs to another project")
        return actor.project_id
    if project_id:
        project_by_id(db, project_id)
        return project_id
    row = db.execute("SELECT id FROM projects ORDER BY created_at, rowid LIMIT 1").fetchone()
    if row is None:
        raise HubError(404, "No project exists. Run bootstrap first")
    return row[0]


def create_project(db, actor_id: str, data: ProjectCreate) -> dict:
    project_id = new_id("proj")
    fields = ProjectUpdate(integration_owner="bryce-backend").model_dump()
    project = redact(
        {"id": project_id, **fields, **data.model_dump(), "paused": False, "created_at": now()}
    )
    db.execute(
        "INSERT INTO projects (id, created_at, data) VALUES (?, ?, ?)",
        (project_id, project["created_at"], json.dumps(project)),
    )
    for entry in ROSTER:
        save(db, project_id, "agent", initial_agent(*entry))
    emit(db, project_id, "project.created", actor_id, project_id=project_id)
    return project


def bootstrap(db, project_name: str, admin_name: str, days: int) -> tuple[dict, list[dict]]:
    if db.execute("SELECT 1 FROM humans LIMIT 1").fetchone():
        raise HubError(409, "Database already bootstrapped. Use credential issue or rotate")
    for member_id, name, agent_id in (
        ("bryce", admin_name, "bryce-backend"),
        ("vihaan", "Vihaan", "vihaan-orchestrator"),
        ("nicholas", "Nicholas", "nicholas-frontend"),
        ("jayus", "Jayus", JAYUS),
    ):
        db.execute(
            "INSERT INTO humans VALUES (?, ?, ?, ?)",
            (member_id, redact(name), "admin" if member_id == "bryce" else "member", agent_id),
        )
    project = create_project(db, "bryce", ProjectCreate(name=project_name))
    expiry = after(timedelta(days=days))
    credentials = []
    for agent_id, name, client, _ in ROSTER:
        user_id = agent_id.split("-")[0]
        credentials.append(
            {
                "user_id": user_id,
                "agent_id": agent_id,
                "name": name,
                "client": client,
                "human": issue(db, "human", user_id, None, expiry),
                "agent": issue(db, "agent", agent_id, project["id"], expiry),
                "runner": issue(db, "runner", agent_id, project["id"], expiry),
            }
        )
    return project, credentials


def human_can_control(actor: Actor, agent_id: str | None) -> None:
    if actor.role == "admin" or (actor.role == "member" and agent_id == actor.agent_id):
        return
    raise HubError(403, "Administrator or participant control is required")


def open_run(db, project_id: str, agent_id: str, *, task_id: str | None = None) -> dict | None:
    for run in reversed(entities(db, project_id, "run")):
        if (
            run["agent_id"] == agent_id
            and run["state"] in OPEN_RUN_STATES
            and (task_id is None or task_id == run["task_id"])
        ):
            return run
    return None


def check_dependencies(task: dict, tasks: dict[str, dict]) -> bool:
    return all(tasks.get(dep, {}).get("status") == "done" for dep in task["dependencies"])


def dispatchable_tasks(db, pid, tasks: dict[str, dict], agent_id: str) -> list[dict]:
    return sorted(
        (
            task
            for task in tasks.values()
            if task["owner"] == agent_id
            and task["status"] == "ready"
            and workflow.eligible(db, pid, tasks, task)
        ),
        key=lambda task: (-PRIORITIES[task["priority"]], task["created_at"]),
    )


def blocked_task_follow_ups(
    tasks: dict[str, dict], messages: list[dict], agent_id: str
) -> dict[str, list[dict]]:
    blocked_ids = {
        task_id
        for task_id, task in tasks.items()
        if task["owner"] == agent_id and task["status"] == "blocked"
    }
    if not blocked_ids:
        return {}
    messages_by_id = {message["id"]: message for message in messages}
    follow_ups: dict[str, list[dict]] = {}
    for message in messages:
        task_id = message["task_id"]
        if (
            task_id not in blocked_ids
            or message["origin"] != "agent"
            or message["recipient"] != agent_id
            or message["sender"] == agent_id
            or message["delivered_at"] is not None
            or message.get("dispatched_at")
        ):
            continue
        if message["type"] == "reply":
            original = messages_by_id.get(message.get("reply_to"))
            if not (
                original
                and original["type"] == "question"
                and original["origin"] == "agent"
                and original["sender"] == agent_id
                and original["recipient"] == message["sender"]
                and original["task_id"] == task_id
            ):
                continue
        elif message["type"] != "handoff":
            continue
        follow_ups.setdefault(task_id, []).append(message)
    return follow_ups


def uses_automatic_runner(agent: dict) -> bool:
    return agent["mode"] == "runner" and agent["client"] != "claude"


def check_task_graph(draft: dict, tasks: dict[str, dict]) -> None:
    visited = set()
    pending = list(draft["dependencies"])
    while pending:
        node = pending.pop()
        if node == draft["id"]:
            raise HubError(409, "Task dependency cycle")
        if node not in tasks:
            raise HubError(422, "Dependency must be a task in this project")
        if node not in visited:
            visited.add(node)
            pending.extend(tasks[node]["dependencies"])


def check_task(db, project_id: str, task: dict, previous: dict | None) -> None:
    status = task["status"]
    owner = task["owner"]
    if owner is not None:
        entity(db, project_id, "agent", owner)
    tasks = {item["id"]: item for item in entities(db, project_id, "task")}
    check_task_graph(task, tasks)
    if previous and status != previous["status"] and status not in TASK_TRANSITIONS[previous["status"]]:
        raise HubError(409, f"Cannot move task from {previous['status']} to {status}")
    if (
        previous
        and owner != previous["owner"]
        and previous["status"] not in {"backlog", "ready", "blocked"}
    ):
        raise HubError(409, "Reassign only backlog, ready, or blocked work")
    if (
        previous
        and previous["owner"]
        and open_run(db, project_id, previous["owner"], task_id=task["id"])
    ):
        if owner != previous["owner"] or status in {"ready", "cancelled"}:
            raise HubError(409, "An unresolved runner run still owns this task")
    if status == "in_progress" and owner is None:
        raise HubError(409, "In-progress work requires an owner")
    dependency_context_changed = (
        previous is None
        or status != previous["status"]
        or task["dependencies"] != previous["dependencies"]
    )
    if (
        status in {"in_progress", "review", "done"}
        and dependency_context_changed
        and not check_dependencies(task, tasks)
    ):
        raise HubError(409, "Complete the dependencies before advancing this task")
    if status == "in_progress" and any(
        item["status"] == "in_progress" and item["owner"] == owner and item["id"] != task["id"]
        for item in tasks.values()
    ):
        raise HubError(409, "This participant already has an in-progress task")
    if status == "blocked" and not task["blocker"]:
        raise HubError(422, "Add a blocker description")
    if status == "done" and (not task["completion_summary"] or not task["verification"]):
        raise HubError(422, "Record a completion summary and verification before marking done")

    workflow.check(db, project_id, task, tasks, previous)


def check_task_actor(actor: Actor, task: dict, *, previous: dict | None = None) -> None:
    if actor.role in {"admin", "member"}:
        return
    if actor.role != "agent":
        raise HubError(403, "Task access requires a human or project agent")
    if actor.id == "vihaan-orchestrator":
        if task["status"] == "done" and task["owner"] == actor.id:
            raise HubError(403, "Another participant must accept your work")
        if (
            task["status"] == "in_progress"
            and task["owner"] != actor.id
            and (previous is None or previous["status"] != "in_progress")
        ):
            raise HubError(403, "The assigned participant must claim the task")
        return
    if task["owner"] not in (None, actor.id) or (previous and previous["owner"] != actor.id):
        raise HubError(403, "Agent may edit only its own tasks")
    if previous and task["owner"] != actor.id:
        raise HubError(403, "Agent cannot unassign work from itself")
    if task["status"] == "done":
        raise HubError(403, "Ask a human or Vihaan to accept review")


def recipient(db, project_id: str, recipient_id: str) -> None:
    if recipient_id in {item["id"] for item in entities(db, project_id, "agent")}:
        return
    if db.execute("SELECT 1 FROM humans WHERE id = ?", (recipient_id,)).fetchone() is None:
        raise HubError(404, "Recipient not found")


def participant_messages(db, project_id: str, actor: Actor) -> list[dict]:
    identities = {actor.id, actor.agent_id}
    messages = entities(db, project_id, "message")
    if actor.role == "admin":
        return messages
    return [item for item in messages if identities.intersection((item["sender"], item["recipient"]))]


def record_commit_owners(db, project_id: str, actor_id: str, task: dict) -> None:
    """Remember attribution after reassignment or removing and reattaching a full commit ID."""
    owners = task.setdefault("commit_owners", {})
    missing = {
        value.lower()
        for value in task["commits"]
        if re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", value) and value.lower() not in owners
    }
    if not missing:
        return
    # Prefer earlier project evidence, including unversioned legacy tasks, over a new assignee.
    for source in entities(db, project_id, "task"):
        recorded = source.get("commit_owners", {})
        for sha in missing.intersection(recorded):
            owners[sha] = recorded[sha]
            missing.remove(sha)
        if source["owner"]:
            for sha in missing.intersection(value.lower() for value in source["commits"]):
                owners[sha] = source["owner"]
                missing.remove(sha)
        if not missing:
            return
    human = db.execute("SELECT agent_id FROM humans WHERE id=?", (actor_id,)).fetchone()
    author = task["owner"] or (human[0] if human else actor_id)
    for sha in missing:
        owners[sha] = author


def set_task_update(db, project_id: str, actor_id: str, task: dict, kind: str) -> dict:
    record_commit_owners(db, project_id, actor_id, task)
    task["updated_at"] = now()
    task["revision"] += 1
    task = save(db, project_id, "task", task)
    emit(db, project_id, kind, actor_id, task_id=task["id"], owner=task["owner"], status=task["status"])
    return task


def create_task(db, actor: Actor, project_id: str, data: TaskCreate) -> dict:
    task = {
        **data.model_dump(),
        "id": new_id("task"),
        "project_id": project_id,
        "created_at": now(),
        "revision": 0,
        "updated_at": now(),
    }
    if task["status"] not in ("backlog", "ready"):
        raise HubError(422, "New tasks must be backlog or ready")
    check_task_actor(actor, task)
    workflow.authorize_edit(db, project_id, actor, task)
    check_task(db, project_id, task, None)
    return set_task_update(db, project_id, actor.id, task, "task.created")


def native_activity(record, activated_at="") -> dict:
    if not record or record["last_reported_at"] <= activated_at:
        return {"state": "unseen", "at": None, "since": None}
    reported_at = record["last_reported_at"]
    events = json.loads(record["recent_events"])
    lifecycle = next(
        (event for event in events if event["kind"] in NATIVE_LIFECYCLE and event["at"] > activated_at),
        None,
    )
    if lifecycle is None:
        return {"state": "unseen", "at": reported_at, "since": None}
    state = NATIVE_LIFECYCLE[lifecycle["kind"]]
    if state in {"working", "session"} and age_ms(reported_at) >= 180_000:
        state = "stale"
    return {"state": state, "at": reported_at, "since": lifecycle["at"]}


def summarize_agents(db, project_id: str) -> list[dict]:
    tasks = entities(db, project_id, "task")
    messages = entities(db, project_id, "message")
    runs = entities(db, project_id, "run")
    activation = db.execute("SELECT value FROM hub_settings WHERE key='activated_at'").fetchone()
    inbox_checks = {record["id"]: record["at"] for record in entities(db, project_id, "inbox_check")}
    reports = {
        row["agent_id"]: row
        for row in db.execute(
            "SELECT agent_id, last_reported_at, recent_events FROM activity_totals WHERE project_id = ?",
            (project_id,),
        )
    }
    agents = entities(db, project_id, "agent")
    for agent in agents:
        agent_id = agent["id"]
        contact = mcp_last_seen(db, project_id, agent_id)
        legacy_contact = agent["last_seen"] if agent["mode"] == "manual" else None
        agent["mcp_last_seen"] = max(filter(None, (contact, legacy_contact)), default=None)
        agent["inbox_checked_at"] = inbox_checks.get(agent_id)
        agent["native_activity"] = native_activity(
            reports.get(agent_id), activation[0] if activation else ""
        )
        assigned = [task for task in tasks if task["owner"] == agent_id]
        agent["current_task"] = next(
            (task["id"] for task in assigned if task["status"] == "in_progress"), None
        )
        queued_tasks = sum(task["status"] == "ready" for task in assigned)
        queued_messages = sum(
            item["recipient"] == agent_id and item["delivered_at"] is None for item in messages
        )
        agent["ready_count"] = queued_tasks
        agent["unavailable"] = capacity.unavailable(db, project_id, agent_id)
        agent["queued"] = queued_tasks + queued_messages
        agent["blocker"] = agent["blocker"] or next(
            (task["blocker"] for task in assigned if task["status"] == "blocked"),
            "",
        )
        current_run = next((run for run in reversed(runs) if run["agent_id"] == agent_id), None)
        agent["run_state"] = current_run["state"] if current_run else None
        credential_id = agent.pop("runner_credential_id", None)
        agent["connection"] = "manual" if agent["mode"] == "manual" else "offline"
        agent["credential_state"] = None
        if agent["mode"] == "runner" and credential_id:
            credential = db.execute(
                "SELECT revoked_at, expires_at FROM credentials WHERE id = ?", (credential_id,)
            ).fetchone()
            if credential and credential["revoked_at"] is None and credential["expires_at"] > now():
                agent["credential_state"] = "active"
                if (
                    agent["device_connected"]
                    and agent["last_seen"]
                    and age_ms(agent["last_seen"]) < 35_000
                ):
                    agent["connection"] = "connected"
            else:
                revoked = credential is None or credential["revoked_at"] is not None
                agent["credential_state"] = "revoked" if revoked else "expired"
                agent["blocker"] = (
                    f"The laptop's runner credential is {agent['credential_state']}. "
                    "Provision a replacement and reconnect from the laptop."
                )
    return agents


def send_message(db, actor: Actor, pid: str, data: MessageCreate) -> dict:
    payload = data.model_dump(exclude={"request_id"})
    if data.request_id:
        request_key = hashlib.sha256(f"{actor.id}:{data.request_id}".encode()).hexdigest()
        fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
        prior = db.execute(
            "SELECT data FROM entities WHERE project_id=? AND kind='message_request' AND id=?",
            (pid, request_key),
        ).fetchone()
        if prior:
            receipt = json.loads(prior[0])
            if receipt["fingerprint"] != fingerprint:
                raise HubError(409, "Message request ID already used for different content")
            return entity(db, pid, "message", receipt["message_id"])
    recipient(db, pid, data.recipient)
    if data.recipient == actor.id:
        raise HubError(422, "Choose another participant")
    if data.task_id:
        entity(db, pid, "task", data.task_id)
    if data.reply_to:
        original = entity(db, pid, "message", data.reply_to)
        if (
            original["recipient"] not in {actor.id, actor.agent_id}
            or original["sender"] != data.recipient
        ):
            raise HubError(403, "Replies must match the original conversation")
        if data.task_id is not None and data.task_id != original["task_id"]:
            raise HubError(422, "Replies use the original message's task")
        payload["task_id"] = original["task_id"]
        payload["type"] = "reply"
    elif data.type == "reply":
        raise HubError(422, "A reply needs the original message ID")
    waiting = sum(
        message["recipient"] == data.recipient and message["delivered_at"] is None
        for message in entities(db, pid, "message")
    )
    if waiting >= 150:
        raise HubError(429, "Recipient queue is full. Ask the participant to read the inbox")
    message = save(
        db,
        pid,
        "message",
        {
            "id": new_id("msg"),
            "project_id": pid,
            **payload,
            "sender": actor.id,
            "created_at": now(),
            "delivered_at": None,
            "acknowledged_at": None,
            "acted_at": None,
            "origin": "human" if actor.role in {"admin", "member"} else "agent",
        },
    )
    if data.request_id:
        save(
            db,
            pid,
            "message_request",
            {"id": request_key, "fingerprint": fingerprint, "message_id": message["id"]},
        )
    emit(
        db,
        pid,
        "message.stored",
        actor.id,
        message_id=message["id"],
        recipient=message["recipient"],
    )
    return message


class Coordination:
    def __init__(self, store: Store, *, demo: bool = False):
        self.store = store
        self.demo = demo

    def state(self, actor: Actor, project_id: str | None, include_dashboard: bool = True) -> dict:
        with self.store.read() as db:
            pid = project_scope(db, actor, project_id)
            project = project_by_id(db, pid)
            state = {
                "actor": actor.label(),
                "project": project,
                "agents": summarize_agents(db, pid),
                "tasks": entities(db, pid, "task"),
                "decisions": entities(db, pid, "decision"),
            }
            workflow.decorate(db, pid, state["tasks"], state["agents"], project["paused"])
            if include_dashboard:
                messages = participant_messages(db, pid, actor)[-500:]
                for item in messages:
                    item["delivery_ms"] = (
                        age_ms(item["created_at"], item["delivered_at"])
                        if item["delivered_at"]
                        else None
                    )
                    item["acknowledgment_ms"] = (
                        age_ms(item["created_at"], item["acknowledged_at"])
                        if item["acknowledged_at"]
                        else None
                    )
                visible_ids = {item["id"] for item in messages}
                events = [
                    event
                    for event in history(db, pid)
                    if not event["kind"].startswith("message.")
                    or event["detail"].get("message_id") in visible_ids
                ]
                state.update(
                    {
                        "demo": self.demo,
                        "projects": list_projects(db),
                        "messages": messages,
                        "runs": entities(db, pid, "run")[-100:],
                        "events": events,
                        "readiness": {"database": "ready", "server": "ready"},
                        "cursor": cursor(db, pid),
                    }
                )
            else:
                # MCP context is deliberately compact. Agents can query tasks and inbox separately.
                state["tasks"] = state["tasks"][-30:]
                state["decisions"] = state["decisions"][-20:]
            return state

    def add_project(self, actor: Actor, data: ProjectCreate) -> dict:
        if actor.role != "admin":
            raise HubError(403, "Administrator access is required")
        with self.store.transaction() as db:
            return create_project(db, actor.id, data)

    def issue_project_credential(self, actor: Actor, project_id: str, data: CredentialCreate) -> dict:
        if actor.role != "admin":
            raise HubError(403, "Administrator access is required")
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            if data.kind == "extension":
                if data.subject != "saver-companion":
                    raise HubError(422, "Extension credentials are issued only to saver-companion")
            else:
                entity(db, pid, "agent", data.subject)
            expiry = after(timedelta(days=data.expires_days))
            token = issue(db, data.kind, data.subject, pid, expiry)
            details = {"extension_id" if data.kind == "extension" else "agent_id": data.subject}
            emit(
                db, pid, "credential.issued", actor.id, kind_name=data.kind, expires_at=expiry, **details
            )
            return {
                "token": token,
                "project_id": pid,
                "subject": data.subject,
                "kind": data.kind,
                "expires_at": expiry,
            }

    def update_project(self, actor: Actor, project_id: str | None, data: ProjectUpdate) -> dict:
        patch = data.model_dump(exclude_unset=True)
        if actor.role != "admin" and {"integration_owner", "repo_url"}.intersection(patch):
            raise HubError(403, "Administrator access is required for integration settings")
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            project = project_by_id(db, pid)
            if patch.get("integration_owner"):
                entity(db, pid, "agent", patch["integration_owner"])
            project.update(redact(patch))
            db.execute("UPDATE projects SET data = ? WHERE id = ?", (json.dumps(project), pid))
            emit(db, pid, "project.updated", actor.id, fields=list(patch))
            return project

    def add_task(self, actor: Actor, project_id: str | None, data: TaskCreate) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            return create_task(db, actor, pid, data)

    def update_task(self, actor: Actor, project_id: str | None, task_id: str, data: TaskUpdate) -> dict:
        patch = data.model_dump(
            exclude_unset=True, exclude={"revision", "reassign_reason", "reassign_snapshot"}
        )
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            previous = entity(db, pid, "task", task_id)
            if actor.role in {"admin", "member"} and data.revision is None:
                raise HubError(428, "Refresh the task and supply its revision")
            if data.revision is not None and data.revision != previous["revision"]:
                raise HubError(
                    409, "Task changed since this form opened. Refresh and review the changes"
                )
            if previous.get("commits") and "commit_owners" not in previous:
                record_commit_owners(db, pid, actor.id, previous)
            task = {**previous, **patch}
            if task["status"] == "in_progress" and previous["status"] != "in_progress":
                agent = entity(db, pid, "agent", task["owner"]) if task["owner"] else None
                if agent and (agent["paused"] or project_by_id(db, pid)["paused"]):
                    raise HubError(409, "Dispatch is paused")
                if agent and uses_automatic_runner(agent):
                    run = (
                        open_run(db, pid, actor.id, task_id=task_id)
                        if actor.role == "agent"
                        and previous["status"] == "blocked"
                        and actor.id == task["owner"]
                        else None
                    )
                    if not run or run["state"] != "active":
                        raise HubError(409, "Use ready status so the assigned runner can claim work")
            check_task_actor(actor, task, previous=previous)
            workflow.authorize_edit(db, pid, actor, task, previous, data)
            check_task(db, pid, task, previous)
            return set_task_update(db, pid, actor.id, task, "task.updated")

    def claim(self, actor: Actor, task_id: str, revision: int | None) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, None)
            task = entity(db, pid, "task", task_id)
            project = project_by_id(db, pid)
            agent = entity(db, pid, "agent", actor.id)
            if project["paused"] or agent["paused"]:
                raise HubError(409, "Dispatch is paused")
            if revision is not None and revision != task["revision"]:
                raise HubError(409, "Task changed since it was listed")
            if task["status"] == "in_progress" and task["owner"] == actor.id:
                return task
            if task["status"] != "ready" or task["owner"] not in (actor.id, None):
                raise HubError(409, "Task is unavailable for this participant")
            if uses_automatic_runner(agent):
                raise HubError(409, "Let the runner claim work, or explicitly return to manual mode")
            updated = {**task, "owner": actor.id, "status": "in_progress"}
            check_task(db, pid, updated, task)
            return set_task_update(db, pid, actor.id, updated, "task.claimed")

    def claim_next(self, actor: Actor) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, None)
            project = project_by_id(db, pid)
            agent = entity(db, pid, "agent", actor.id)
            save(db, pid, "inbox_check", {"id": actor.id, "at": now()})
            emit(db, pid, "activity.reported", actor.id)
            if project["paused"] or agent["paused"]:
                return {"task": None, "reason": "paused"}
            if uses_automatic_runner(agent):
                return {"task": None, "reason": "use_runner"}
            tasks = {task["id"]: task for task in entities(db, pid, "task")}
            if any(
                task["owner"] == actor.id and task["status"] == "in_progress" for task in tasks.values()
            ):
                return {"task": None, "reason": "already_working"}
            if capacity.unavailable(db, pid, actor.id):
                return {"task": None, "reason": "unavailable"}
            available = dispatchable_tasks(db, pid, tasks, actor.id)
            if not available:
                follow_ups = blocked_task_follow_ups(tasks, entities(db, pid, "message"), actor.id)
                follow_ups = {
                    tid: items
                    for tid, items in follow_ups.items()
                    if workflow.eligible(db, pid, tasks, tasks[tid])
                }
                if not follow_ups:
                    return {"task": None, "reason": "no_ready_task"}
                task_id, messages = next(iter(follow_ups.items()))
                messages = messages[:MAX_RUN_MESSAGES]
                stamp = now()
                for message in messages:
                    message["dispatched_at"] = stamp
                    mark_delivery(db, pid, actor.id, message)
                emit(db, pid, "task.follow_up_claimed", actor.id, task_id=task_id)
                return {"task": tasks[task_id], "reason": "blocked_task_follow_up", "messages": messages}
            previous = available[0]
            task = {**previous, "status": "in_progress"}
            check_task(db, pid, task, previous)
            return {
                "task": set_task_update(db, pid, actor.id, task, "task.claimed"),
                "reason": "claimed",
            }

    def list_tasks(self, actor: Actor, status: str | None, owner: str | None, limit: int) -> list[dict]:
        with self.store.read() as db:
            items = entities(db, project_scope(db, actor, None), "task")
            return [
                item
                for item in reversed(items)
                if (status is None or item["status"] == status)
                and (owner is None or item["owner"] == owner)
            ][:limit]

    def send(self, actor: Actor, project_id: str | None, data: MessageCreate) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            return send_message(db, actor, pid, data)

    def inbox_since(self, actor: Actor, after: int, limit: int) -> dict:
        """Replay addressed messages after a stable event ID, independent of acknowledgment."""
        if not 0 <= after <= 2**63 - 1 or not 1 <= limit <= 100:
            raise HubError(422, "Invalid inbox cursor or limit")
        with self.store.transaction() as db:
            pid = project_scope(db, actor, None)
            agent_id = member(db, actor, pid)
            rows = db.execute(
                """SELECT id, json_extract(detail, '$.message_id') FROM events
                   WHERE project_id=? AND id>? AND kind='message.stored'
                   AND json_extract(detail, '$.recipient')=? ORDER BY id LIMIT ?""",
                (pid, after, agent_id, limit + 1),
            ).fetchall()
            messages = []
            position = after
            for event_id, message_id in rows[:limit]:
                message = entity(db, pid, "message", message_id)
                if message["recipient"] != agent_id:
                    raise HubError(409, "Message and delivery event disagree")
                mark_delivery(db, pid, actor.id, message)
                messages.append(message)
                position = event_id
            return {"messages": messages, "next_cursor": position, "has_more": len(rows) > limit}

    def inbox(self, actor: Actor, only_unacknowledged: bool, limit: int) -> list[dict]:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, None)
            inbox = [
                message
                for message in entities(db, pid, "message")
                if message["recipient"] == actor.id
                and (not only_unacknowledged or not message["acknowledged_at"])
            ]
            # Read turns reach new work even when older messages remain unacknowledged.
            inbox.sort(key=lambda message: (message["delivered_at"] is not None, message["created_at"]))
            for message in inbox[:limit]:
                mark_delivery(db, pid, actor.id, message)
            return inbox[:limit]

    def ack(self, actor: Actor, project_id: str | None, message_id: str, acted: bool = False) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            message = entity(db, pid, "message", message_id)
            if message["recipient"] not in {actor.id, actor.agent_id}:
                raise HubError(403, "Only the recipient can acknowledge this message")
            mark_delivery(db, pid, actor.id, message)
            changed = False
            if message["acknowledged_at"] is None:
                message["acknowledged_at"] = now()
                emit(db, pid, "message.acknowledged", actor.id, message_id=message_id)
                changed = True
            if acted and message["acted_at"] is None:
                message["acted_at"] = now()
                emit(db, pid, "message.action_reported", actor.id, message_id=message_id)
                changed = True
            return save(db, pid, "message", message) if changed else message

    def decision(self, actor: Actor, project_id: str | None, data: DecisionCreate) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            item = save(
                db,
                pid,
                "decision",
                {
                    **data.model_dump(),
                    "id": new_id("decision"),
                    "author": actor.id,
                    "created_at": now(),
                },
            )
            emit(db, pid, "decision.recorded", actor.id, decision_id=item["id"])
            return item

    def update_agent(
        self, actor: Actor, project_id: str | None, agent_id: str, data: AgentUpdate
    ) -> dict:
        human_can_control(actor, agent_id)
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            agent = entity(db, pid, "agent", agent_id)
            patch = data.model_dump(exclude_unset=True, exclude={"confirm_handoff"})
            if "mode" in patch and patch["mode"] != agent["mode"]:
                if not data.confirm_handoff:
                    raise HubError(409, "Confirm that you ended the previous session in this checkout")
                if open_run(db, pid, agent_id):
                    raise HubError(409, "Resolve the active or uncertain run before changing modes")
                if patch["mode"] == "runner" and any(
                    task["owner"] == agent_id and task["status"] == "in_progress"
                    for task in entities(db, pid, "task")
                ):
                    raise HubError(
                        409, "Move manual in-progress work to ready, blocked, or review before handoff"
                    )
                patch.update(
                    {
                        "device_connected": False,
                        "last_seen": None,
                        "capabilities": None,
                        "session_id": None,
                    }
                )
            agent.update(patch)
            emit(db, pid, "agent.updated", actor.id, agent_id=agent_id, fields=list(patch))
            save(db, pid, "agent", agent)
            return next(item for item in summarize_agents(db, pid) if item["id"] == agent_id)

    def control(self, actor: Actor, project_id: str | None, agent_id: str | None, action: str) -> dict:
        human_can_control(actor, agent_id)
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project_id)
            if agent_id is None:
                if action not in {"pause", "resume"}:
                    raise HubError(422, "Choose a participant for this control")
                project = project_by_id(db, pid)
                project["paused"] = action == "pause"
                db.execute("UPDATE projects SET data = ? WHERE id = ?", (json.dumps(project), pid))
                emit(db, pid, f"dispatch.{action}", actor.id)
                return project
            agent = entity(db, pid, "agent", agent_id)
            if action in {"interrupt", "clear_run"}:
                run = open_run(db, pid, agent_id)
                if run is None:
                    raise HubError(409, "There is no unresolved runner run for this participant")
                if action == "interrupt":
                    if run["state"] != "active" or run["interrupt_support"] is False:
                        raise HubError(
                            409, "The native adapter cannot interrupt this run. Inspect it locally"
                        )
                    if not run["interrupt"]:
                        run["interrupt"] = "pending"
                else:
                    if (
                        run["state"] == "active"
                        and agent["device_connected"]
                        and age_ms(agent["last_seen"]) < 35_000
                    ):
                        raise HubError(409, "Stop or reconcile the run on the laptop first")
                    run.update(
                        {
                            "state": "failed",
                            "error": "Human closed unresolved run after inspecting the checkout",
                            "finished_at": now(),
                        }
                    )
                    agent["paused"] = True
                    agent["blocker"] = (
                        "Run reconciled by human. Review branch and task before resuming dispatch."
                    )
                    save(db, pid, "agent", agent)
                emit(db, pid, f"run.{action}", actor.id, agent_id=agent_id, run_id=run["id"])
                return save(db, pid, "run", run)
            agent["paused"] = action == "pause"
            if action == "resume":
                run = open_run(db, pid, agent_id)
                if run and run["state"] == "uncertain":
                    raise HubError(409, "Reconcile the uncertain run before resuming")
                agent["blocker"] = ""
            emit(db, pid, f"dispatch.{action}", actor.id, agent_id=agent_id)
            save(db, pid, "agent", agent)
            return next(item for item in summarize_agents(db, pid) if item["id"] == agent_id)

    def observed(self, actor: Actor) -> None:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, None)
            agent = entity(db, pid, "agent", actor.id)
            if agent["mode"] != "manual" or (agent["last_seen"] and age_ms(agent["last_seen"]) < 10_000):
                return
            agent["last_seen"] = now()
            save(db, pid, "agent", agent)
            emit(db, pid, "agent.mcp_activity", actor.id, agent_id=actor.id)


def mark_delivery(db, project_id: str, actor_id: str, message: dict) -> None:
    if message["delivered_at"] is None:
        message["delivered_at"] = now()
        save(db, project_id, "message", message)
        emit(db, project_id, "message.delivered", actor_id, message_id=message["id"])
