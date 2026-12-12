"""Task scheduling constraints. All edits and final checks run inside the caller's write lock."""

from unicodedata import normalize

from .store import HubError, emit, now, redact


def lead(actor):
    return actor.role == "admin" or (actor.role == "member" and actor.agent_id == "vihaan-orchestrator")


def authorize_edit(db, pid, actor, task, previous=None, data=None):
    from . import event

    if not lead(actor):
        if previous and previous.get("review_required") and not task["review_required"]:
            raise HubError(403, "Only the human lead or administrator may remove a review requirement")
        if (
            task.get("kind") in {"planning", "demo", "polish"}
            and event.enabled(db, pid)
            and event.summary(db, pid)["frozen"]
            and (previous is None or event._scope(previous) != event._scope(task))
        ):
            raise HubError(403, "Ask the human lead to authorize a freeze exception")
    if not previous or task["owner"] == previous["owner"] or not previous["owner"]:
        return
    if not lead(actor):
        raise HubError(403, "Only the human lead or administrator can reassign an existing owner")
    if not data.reassign_reason or not data.reassign_snapshot:
        # Older dashboard clients could transfer unopened backlog items without special fields.
        # Keep that path only outside event operation and retain any recorded source reference.
        if event.enabled(db, pid) or previous["status"] != "backlog":
            raise HubError(
                422,
                "Give a reason and record the latest commit or working-tree snapshot before reassignment",
            )
    change = dict(
        at=now(),
        by=actor.id,
        previous_owner=previous["owner"],
        new_owner=task["owner"],
        revision=previous["revision"],
        reason=data.reassign_reason or "Backlog reassignment",
        snapshot=data.reassign_snapshot or (previous["commits"] or ["No checkpoint reported"])[-1],
    )
    if redact(change) != change:
        raise HubError(422, "Remove secrets from the handoff")
    task["reassignments"] = [*previous.get("reassignments", []), change][-20:]
    emit(db, pid, "task.reassigned", actor.id, task_id=task["id"], **change)


def _canonical(path):
    return normalize("NFC", path.casefold())


def conflict(task, tasks):
    """A declared directory reserves descendants. Only Hub claims are enforceable."""
    paths = [_canonical(p) for p in task.get("paths", [])]
    branch = _canonical(task.get("branch", "").strip())
    if not paths and not branch:
        return None
    for active in tasks.values():
        if active["id"] == task["id"] or active["status"] != "in_progress":
            continue
        if branch and branch == _canonical(active.get("branch", "").strip()):
            return f"Branch already claimed by {active['id']}"
        for name in active.get("paths", []):
            path = _canonical(name)
            if any(path == p or path.startswith(p + "/") or p.startswith(path + "/") for p in paths):
                return f"Editing scope overlaps {active['id']}"
    return None


def eligible(db, pid, tasks, task):
    from . import event

    return (
        all(tasks.get(k, {}).get("status") == "done" for k in task["dependencies"])
        and not conflict(task, tasks)
        and event.can_start(db, pid, task)
    )


def decorate(db, pid, items, agents, paused):
    """Compute blockers without persisting transient readiness or altering task revisions."""
    from . import event

    tasks = {t["id"]: t for t in items}
    unavailable = {a["id"] for a in agents if a["paused"] or a.get("unavailable")}
    busy = {a["id"] for a in agents if a.get("current_task")}
    event_active = event.enabled(db, pid)
    for task in items:
        if task["status"] not in ("ready", "backlog", "blocked"):
            continue
        reasons = [
            "Waiting for " + dep
            for dep in task["dependencies"]
            if tasks.get(dep, {}).get("status") != "done"
        ]
        if paused or task["owner"] in unavailable:
            reasons.append("Dispatch paused or owner unavailable")
        if task["owner"] in busy:
            reasons.append("Owner has an active task")
        if overlap := conflict(task, tasks):
            reasons.append(overlap)
        if event_active and not event.can_start(db, pid, task):
            reasons.append("Event timing or freeze prevents starting")
        task["start_blockers"] = reasons


def check(db, pid, task, tasks, previous):
    from . import capacity, event
    from .reviews import approved_revision

    event.guard(db, pid, task, previous)
    if task["status"] == "in_progress":
        if not previous or previous["status"] != "in_progress":
            if capacity.unavailable(db, pid, task["owner"]):
                raise HubError(409, "Owner unavailable. Check capacity or arrange a handoff")
        if reason := conflict(task, tasks):
            raise HubError(409, reason)
    if (
        task["status"] == "done"
        and previous
        and (
            previous["status"] == "review"
            or task.get("review_required")
            or previous.get("review_required")
        )
    ):
        required = task.get("review_required") or previous.get("review_required")
        if any(
            task.get(k) != previous.get(k)
            for k in (
                "title",
                "owner",
                "scope",
                "objective",
                "acceptance_criteria",
                "commits",
                "branch",
                "base_commit",
                "dependencies",
            )
        ) or any(
            task.get(k, default) != previous.get(k, default)
            for k, default in (
                ("paths", []),
                ("interface_version", ""),
                ("kind", "feature"),
                ("review_required", False),
            )
        ):
            if not required:
                return
            raise HubError(409, "Save changes and request review again before marking done")
        approval = approved_revision(db, pid, previous)
        if not approval and required:
            raise HubError(
                409, "Obtain independent approval on the current task revision before marking done"
            )
        if approval:
            task["accepted_review"] = approval
