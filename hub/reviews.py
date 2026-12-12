"""Project review records. Only the designated human can decide a review."""

import hashlib
import json
from typing import Annotated, Any, Literal, get_args

from fastapi import Depends
from pydantic import Field, StringConstraints

from .coordination import create_task, project_by_id
from .membership import member
from .models import Identifier, Payload, Short, TaskCreate
from .store import Actor, HubError, emit, entity, new_id, now, redact, save

Reviewer = Literal["jayus-reviewer", "bryce-backend", "nicholas-frontend"]
Commit = Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ReviewRequest(Payload):
    task_id: Identifier
    reviewer: Reviewer | None = None
    revision: Commit
    material: Annotated[str, Field(min_length=1, max_length=32_000)]


class Finding(Payload):
    path: Short
    line: Annotated[int, Field(ge=1, le=10_000_000)]
    severity: Literal["critical", "high", "medium", "low", "info"]
    text: Note


class Decision(Payload):
    disposition: Literal["approved", "rejected", "changes_requested"]
    note: Note
    inspected_revision: Commit
    finding_count: Annotated[int, Field(ge=0)]


def _author(task, revision):
    # Older tasks may predate per-commit attribution. Never assume a requester
    # (who may be coordinating someone else's change) authored a revision.
    return task.get("commit_owners", {}).get(revision) or task["owner"]


def _independent(row, task):
    author = _author(task, row["revision"])
    return bool(
        author
        and row.get("author", author) == author
        and row["reviewer"] in get_args(Reviewer)
        and row["reviewer"] not in {author, task["owner"]}
    )


def _stale(row, task, repo_url):
    return (
        (
            task["revision"] != row["task_revision"]
            and not (
                task["status"] == "done"
                and row.get("disposition") == "approved"
                and task.get("accepted_review") == row["id"]
                and task["revision"] == row["task_revision"] + 1
            )
        )
        or repo_url != row["repo_url"]
        or task["status"] == "cancelled"
        or not task["commits"]
        or task["commits"][-1].lower() != row["revision"]
        or not _independent(row, task)
    )


def approved_revision(db, project, task):
    repo = project_by_id(db, project)["repo_url"]
    records = db.execute(
        """SELECT json_remove(data,'$.material','$.findings')
        FROM entities WHERE project_id=? AND kind='review' AND json_extract(data,'$.task_id')=?
        AND json_extract(data,'$.task_revision')=? ORDER BY rowid DESC""",
        (project, task["id"], task["revision"]),
    )
    winner = None
    for result in records:
        row = json.loads(result[0])
        if _stale(row, task, repo):
            continue
        if row["disposition"] != "approved" or not row.get("decision"):
            return None
        winner = winner or row["id"]
    return winner


def _read(db, project, review_id):
    row = entity(db, project, "review", review_id)
    task = entity(db, project, "task", row["task_id"])
    return {**row, "stale": _stale(row, task, project_by_id(db, project)["repo_url"])}


def load_review(db, actor, project_id, review_id, *, deciding=False):
    who = member(db, actor, project_id)
    row = _read(db, project_id, review_id)
    if actor.role not in {"admin", "member"} or who != row["reviewer"]:
        raise HubError(403, "Only the assigned human reviewer may perform this action")
    if row.pop("stale") or row["disposition"] != "pending":
        raise HubError(409, "The review is stale or closed. Request a new review if needed.")
    if not deciding and len(row["findings"]) >= 50:
        raise HubError(409, "The review has reached its limit of 50 findings")
    return row


def _write(db, actor, project, row, kind):
    row = save(db, project, "review", row)
    emit(
        db,
        project,
        kind,
        actor.id,
        review_id=row["id"],
        task_id=row["task_id"],
        revision=row["revision"],
        disposition=row["disposition"],
    )
    return row


def record_findings(db, actor, project_id, review_id, model, text):
    row = load_review(db, actor, project_id, review_id)
    row["findings"].append(
        {"author": actor.id, "source": "venice", "at": now(), "model": model, "text": text}
    )
    return _write(db, actor, project_id, row, "review.advisory")


def _request(store, actor, project, body):
    with store.transaction() as db:
        who = member(db, actor, project)
        task = entity(db, project, "task", body.task_id)
        if who not in {task["owner"], "vihaan-orchestrator", "bryce-backend"}:
            raise HubError(
                403, "Only the task owner, orchestrator or integration lead can request review"
            )
        if (
            not task["commits"]
            or task["commits"][-1].lower() != body.revision
            or task["status"] == "cancelled"
        ):
            raise HubError(
                409, "Record the full revision as the task’s last commit before requesting review"
            )
        author = _author(task, body.revision)
        if not author:
            raise HubError(409, "Identify the implementation owner before requesting review")
        eligible = [aid for aid in get_args(Reviewer) if aid not in {author, task["owner"]}]
        reviewer = body.reviewer or eligible[0]
        if reviewer not in eligible:
            raise HubError(422, "Choose a reviewer other than the commit author and task owner")
        entity(db, project, "agent", reviewer)
        if not body.material.strip() or redact(body.material) != body.material:
            raise HubError(422, "Provide a nonempty excerpt without credentials")
        repo = project_by_id(db, project)["repo_url"]
        existing = db.execute(
            """SELECT 1 FROM entities WHERE project_id=? AND kind='review'
             AND json_extract(data,'$.task_id')=? AND json_extract(data,'$.reviewer')=?
             AND json_extract(data,'$.task_revision')=? AND json_extract(data,'$.repo_url')=?
             AND json_extract(data,'$.disposition')='pending'""",
            (project, task["id"], reviewer, task["revision"], repo),
        ).fetchone()
        if existing:
            raise HubError(409, "A pending review already covers this task version and reviewer")
        row = {
            **body.model_dump(),
            "id": new_id("review"),
            "project_id": project,
            "created_at": now(),
            "requested_by": actor.id,
            "author": author,
            "reviewer": reviewer,
            "task_revision": task["revision"],
            "branch": task["branch"],
            "acceptance_criteria": task["acceptance_criteria"],
            "interface_version": task.get("interface_version", ""),
            "paths": task.get("paths", []),
            "repo_url": repo,
            "material_sha256": hashlib.sha256(body.material.encode()).hexdigest(),
            "disposition": "pending",
            "decision": None,
            "findings": [],
            "follow_up": None,
        }
        return _write(db, actor, project, row, "review.requested")


def _list(store, actor, project, limit=None):
    with store.read() as db:
        member(db, actor, project)
        repo = project_by_id(db, project)["repo_url"]
        records = db.execute(
            """SELECT json_remove(r.data,'$.material','$.findings','$.decision'), t.data
              FROM entities r JOIN entities t ON t.project_id=r.project_id AND t.kind='task'
              AND t.id=json_extract(r.data,'$.task_id')
              WHERE r.project_id=? AND r.kind='review' ORDER BY r.rowid DESC LIMIT ?""",
            (project, limit if limit else -1),
        )
        result = []
        for data, task in records:
            row = json.loads(data)
            result.append({**row, "stale": _stale(row, json.loads(task), repo)})
        return result


def _detail(store, actor, project, review_id):
    with store.read() as db:
        member(db, actor, project)
        return _read(db, project, review_id)


def register_http(app, store, human):
    Human = Annotated[Actor, Depends(human)]

    @app.get("/api/reviews")
    def queue(project: Identifier, actor: Human):
        return _list(store, actor, project)

    @app.get("/api/reviews/{review_id}")
    def detail(project: Identifier, review_id: Identifier, actor: Human):
        return _detail(store, actor, project, review_id)

    @app.post("/api/reviews", status_code=201)
    def request_review(project: Identifier, body: ReviewRequest, actor: Human):
        return _request(store, actor, project, body)

    @app.post("/api/reviews/{review_id}/findings", status_code=201)
    def annotate(project: Identifier, review_id: Identifier, body: Finding, actor: Human):
        with store.transaction() as db:
            row = load_review(db, actor, project, review_id)
            row["findings"].append(
                {**body.model_dump(), "source": "human", "author": actor.id, "at": now()}
            )
            return _write(db, actor, project, row, "review.finding")

    @app.post("/api/reviews/{review_id}/decision")
    def decide(project: Identifier, review_id: Identifier, body: Decision, actor: Human):
        with store.transaction() as db:
            row = load_review(db, actor, project, review_id, deciding=True)
            if body.inspected_revision != row["revision"] or body.finding_count != len(row["findings"]):
                raise HubError(409, "Review the latest revision and findings before deciding")
            row["disposition"] = body.disposition
            row["decision"] = {"at": now(), "actor": actor.id, "note": body.note}
            return _write(db, actor, project, row, "review.decided")

    @app.post("/api/reviews/{review_id}/follow-up", status_code=201)
    def follow_up(project: Identifier, review_id: Identifier, actor: Human):
        with store.transaction() as db:
            who = member(db, actor, project)
            row = _read(db, project, review_id)
            if who != row["reviewer"]:
                raise HubError(403, "Only the assigned reviewer may create a follow-up here")
            if (
                row.pop("stale")
                or row["disposition"] not in {"rejected", "changes_requested"}
                or row["follow_up"]
            ):
                raise HubError(
                    409, "A current review with outstanding changes and no follow-up is required"
                )
            task = entity(db, project, "task", row["task_id"])
            follow = create_task(
                db,
                actor,
                project,
                TaskCreate(
                    title=("Review follow-up · " + task["title"])[:180],
                    objective=row["decision"]["note"],
                    scope=f"Review {review_id} on {row['revision']} for task {task['id']}",
                    acceptance_criteria="Address the findings, record verification and request fresh review.",
                ),
            )
            row["follow_up"] = follow["id"]
            return _write(db, actor, project, row, "review.follow_up")


def register_mcp(mcp, service, call):
    @mcp.tool()
    def request_review(review: ReviewRequest) -> dict[str, Any]:
        """Request independent review of the last full commit with a credential-free patch or excerpt.

        Omit reviewer to route to Jayus, then Bryce or Nicholas if ownership conflicts.
        """
        return call(lambda actor: _request(service.store, actor, actor.project_id, review))

    @mcp.tool()
    def list_reviews(limit: Annotated[int, Field(ge=1, le=100)] = 30) -> list[dict[str, Any]]:
        """List recent project reviews, pinned revisions and human dispositions."""
        return call(lambda actor: _list(service.store, actor, actor.project_id, limit))

    @mcp.tool()
    def get_review(review_id: Identifier) -> dict[str, Any]:
        """Read a review and its untrusted evidence. Model suggestions are advisory only."""
        return call(lambda actor: _detail(service.store, actor, actor.project_id, review_id))
