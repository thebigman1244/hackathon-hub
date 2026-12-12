"""Opt-in Pacific event plan and revision-bound release decisions. No Git writes."""

import hashlib
import json
from datetime import date, datetime
from typing import Annotated, Literal, get_args
from zoneinfo import ZoneInfo

from fastapi import Depends, Request
from pydantic import Field, StringConstraints, model_validator

from .membership import member
from .models import Identifier, Payload, Short
from .reviews import Commit, Reviewer, _author, _stale
from .store import Actor, HubError, emit, entities, entity, new_id, now, redact, save

LEAD = "vihaan-orchestrator"
Clock = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1800)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class Milestone(Payload):
    time: Clock
    title: Short
    exit: Reason
    freeze: bool = False


def schedule():
    return [
        Milestone(time=time, title=title, exit=exit, freeze=time == "15:30")
        for time, title, exit in [
            (
                "08:00",
                "Check in",
                "Confirm accounts, access, quotas and team eligibility. No event code before hacking starts.",
            ),
            (
                "08:30",
                "Opening",
                "Confirm the official rules, submission deadline and prepared tooling policy.",
            ),
            (
                "09:00",
                "Choose the demo",
                "Agree on one outcome, must-haves, interfaces and cut list. Confirm rules and assignments.",
            ),
            (
                "09:30",
                "Deploy the skeleton",
                "Reach a minimal deployment. Publish a versioned contract and fixture.",
            ),
            (
                "10:00",
                "Build the first path",
                "Show one real action from input to visible result. Integrate reviewed slices early.",
            ),
            (
                "12:00",
                "Checkpoint and finish core work",
                "Inspect the deployed demo, blockers and actual quotas. Cut scope if needed, then finish the core path.",
            ),
            (
                "15:00",
                "Release candidate",
                "Check tests, loading and error states, demo data, deployment and submission requirements.",
            ),
            (
                "15:30",
                "Feature freeze",
                "Accept fixes by exception. Polish, prepare the pitch and record a backup if permitted.",
            ),
            (
                "17:15",
                "Rehearse and submit",
                "Run two timed rehearsals. Submit with a buffer before the actual deadline and retain confirmation.",
            ),
            (
                "18:30",
                "Demo target",
                "Show the stable release. Keep a fallback ready and record lessons after the event.",
            ),
            ("19:30", "Awards target", "Capture feedback and confirm required links remain accessible."),
            ("20:00", "Close", "Preserve the submission and record transferable lessons."),
        ]
    ]


class Plan(Payload):
    enabled: bool = False
    day: date = date(2027, 1, 23)
    starts: Clock = "09:00"
    deadline: Clock | None = None
    goal: Detail = ""
    must: Detail = ""
    optional: Detail = ""
    cut: Detail = ""
    owner: Reviewer = "jayus-reviewer"
    backup: Reviewer = "bryce-backend"
    milestones: list[Milestone] = Field(default_factory=schedule, min_length=2, max_length=30)

    @model_validator(mode="after")
    def validate_schedule(self):
        times = [m.time for m in self.milestones]
        if times != sorted(set(times)):
            raise ValueError("Use unique milestone times in increasing order")
        if sum(m.freeze for m in self.milestones) != 1:
            raise ValueError("Choose one freeze milestone")
        if self.deadline and self.deadline <= self.starts:
            raise ValueError("The deadline must follow the start")
        if next(m.time for m in self.milestones if m.freeze) < self.starts:
            raise ValueError("Schedule freeze at or after the start")
        if self.owner == self.backup:
            raise ValueError("Choose a different backup")
        if self.enabled and not self.goal:
            raise ValueError("Describe the demo before activating event controls")
        return self


class Change(Payload):
    revision: int = Field(ge=0)
    reason: Reason


class Configure(Change):
    plan: Plan


class Freeze(Change):
    mode: Literal["freeze", "resume", "schedule"]


class ExceptionRequest(Change):
    task_id: Identifier
    task_revision: int = Field(ge=1)
    grant: bool


class MilestoneUpdate(Payload):
    revision: int = Field(ge=0)
    time: Clock
    completed: bool


class Release(Change):
    task_id: Identifier
    review_id: Identifier
    inspected_revision: Commit
    disposition: Literal["authorize", "hold"]


def _read(db, pid):
    rows = entities(db, pid, "event_plan")
    if rows:
        return rows[0]
    return dict(
        id="current",
        revision=0,
        plan=Plan().model_dump(mode="json"),
        mode="schedule",
        completed=[],
        exceptions={},
        last=None,
    )


def enabled(db, pid):
    return bool(
        db.execute(
            """SELECT 1 FROM entities WHERE project_id=? AND kind='event_plan'
        AND id='current' AND json_extract(data,'$.plan.enabled')=1""",
            (pid,),
        ).fetchone()
    )


def _clock():
    return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%dT%H:%M")


def _summary(row):
    plan = row["plan"]
    current = _clock()
    prefix = plan["day"] + "T"
    moments = plan["milestones"]
    deadline = prefix + plan["deadline"] if plan["deadline"] else None
    phase = next((m for m in reversed(moments) if prefix + m["time"] <= current), None)
    upcoming = next((m for m in moments if prefix + m["time"] > current), None)
    started = current >= prefix + plan["starts"]
    closed = bool(deadline and current >= deadline)
    scheduled = prefix + next(m["time"] for m in moments if m["freeze"])
    frozen = plan["enabled"] and (
        closed or row["mode"] == "freeze" or row["mode"] == "schedule" and current >= scheduled
    )
    return dict(
        enabled=plan["enabled"],
        phase="Deadline passed" if closed else phase["title"] if phase else "Preflight",
        started=started,
        closed=closed,
        frozen=frozen,
        deadline=deadline,
        goal=plan["goal"][:240],
        owner=plan["owner"],
        backup=plan["backup"],
        next=None if closed or not upcoming else {"time": upcoming["time"], "title": upcoming["title"]},
        day=plan["day"],
        pacific=current,
        freeze_at=scheduled,
    )


def summary(db, pid):
    return _summary(_read(db, pid))


def _scope(task):
    keys = (
        "owner",
        "title",
        "kind",
        "objective",
        "scope",
        "acceptance_criteria",
        "dependencies",
        "paths",
        "interface_version",
        "base_commit",
        "branch",
        "review_required",
        "contract_id",
        "contract_version",
    )
    return hashlib.sha256(json.dumps([task.get(k) for k in keys], sort_keys=True).encode()).hexdigest()


def _restriction(row, status, task):
    if not status["enabled"]:
        return None
    if status["closed"]:
        return "Event deadline passed. Ask the lead to confirm the plan."
    if not status["started"]:
        return "Event work has not started. Use a separate practice project."
    if status["frozen"] and task.get("kind", "feature") not in {"planning", "demo", "polish"}:
        permit = row["exceptions"].get(task["id"])
        if not permit or permit["scope"] != _scope(task):
            return "Feature freeze. Ask the lead for a scoped correction in Event."
    return None


def can_start(db, pid, task):
    if not enabled(db, pid):
        return True
    row = _read(db, pid)
    return not _restriction(row, _summary(row), task)


def guard(db, pid, task, previous=None):
    if not enabled(db, pid):
        return
    row = _read(db, pid)
    status = _summary(row)
    changed = previous and _scope(previous) != _scope(task)
    active = task["status"] in {"ready", "in_progress"}
    starting = active and (not previous or previous["status"] != task["status"] or changed)
    if status["frozen"] and previous and previous.get("kind", "feature") != task.get("kind", "feature"):
        raise HubError(409, "Resume scope changes before changing a frozen task’s kind")
    if starting and (reason := _restriction(row, status, task)):
        raise HubError(409, reason)


def _merge_owner(plan, task, author):
    return next(
        (
            aid
            for aid in (plan["owner"], plan["backup"], *get_args(Reviewer))
            if aid not in {task["owner"], author}
        ),
        None,
    )


def _queue(db, pid, row, tasks):
    repo = json.loads(db.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()[0])[
        "repo_url"
    ]
    latest = {}
    for release in entities(db, pid, "release"):
        latest[release["task_id"]] = release
    candidates = {}
    # Don't fetch large excerpts or private model payloads to compute readiness.
    for (raw,) in db.execute(
        """SELECT json_remove(data,'$.material','$.findings','$.decision.note')
        FROM entities WHERE project_id=? AND kind='review' ORDER BY rowid""",
        (pid,),
    ):
        review = json.loads(raw)
        task = tasks.get(review["task_id"])
        if not task or _stale(review, task, repo):
            continue
        candidates.setdefault(task["id"], []).append(review)
    queue = []
    for tid, reviews in candidates.items():
        task = tasks[tid]
        review = reviews[-1]
        rev = review["revision"]
        author = _author(task, rev)
        owner = _merge_owner(row["plan"], task, author)
        blockers = []
        if any(r["disposition"] != "approved" or not r["decision"] for r in reviews):
            blockers.append("Clear all current independent reviews")
        if not repo:
            blockers.append("Record the project repository")
        if task["status"] not in {"review", "done"}:
            blockers.append("Move the task to review")
        if not task["acceptance_criteria"].strip():
            blockers.append("Add acceptance criteria")
        if not task["verification"].strip():
            blockers.append("Record verification")
        if not task["branch"].strip():
            blockers.append("Record the task branch")
        if any(tasks.get(dep, {}).get("status") != "done" for dep in task["dependencies"]):
            blockers.append("Complete dependencies")
        decision = latest.get(tid)
        if decision and (decision["review_id"] != review["id"] or decision["owner"] != owner):
            decision = None
        queue.append(
            dict(
                task_id=tid,
                review_id=review["id"],
                revision=rev,
                author=author,
                reviewer=review["reviewer"],
                owner=owner,
                blockers=blockers,
                decision=decision,
            )
        )
    return queue


def _view(db, pid):
    row = _read(db, pid)
    status = _summary(row)
    tasks = {t["id"]: t for t in entities(db, pid, "task")}
    restrictions = {
        tid: reason
        for tid, t in tasks.items()
        if t["status"] in {"ready", "backlog", "blocked"} and (reason := _restriction(row, status, t))
    }
    return dict(**row, status=status, restrictions=restrictions, queue=_queue(db, pid, row, tasks))


def _begin(db, pid, actor, request, change, lead=True):
    who = member(db, actor, pid)
    if request.headers.get("X-Hub-Actor") != actor.id:
        raise HubError(409, "Confirm the signed-in account and reload")
    if actor.role not in {"member", "admin"} or (lead and actor.role != "admin" and who != LEAD):
        raise HubError(403, "Only the human lead or administrator can change the event")
    if redact(change.model_dump(mode="json")) != change.model_dump(mode="json"):
        raise HubError(422, "Remove credentials before saving")
    row = _read(db, pid)
    if row["revision"] != change.revision:
        raise HubError(409, "The plan changed. Refresh before continuing")
    return row, who


def _write(db, pid, actor, row, kind, **details):
    row["revision"] += 1
    row["last"] = dict(actor=actor.id, at=now(), kind=kind, reason=details.get("reason", ""))
    save(db, pid, "event_plan", row)
    emit(db, pid, "event." + kind, actor.id, event_revision=row["revision"], **details)
    return _view(db, pid)


def register_http(app, store, human):
    Human = Annotated[Actor, Depends(human)]

    @app.get("/api/event")
    def read(project: Identifier, actor: Human):
        with store.read() as db:
            member(db, actor, project)
            return _view(db, project)

    @app.get("/api/event/offline")
    def offline(project: Identifier, actor: Human):
        # Only explicit downloads include examples. Normal event refreshes stay compact.
        with store.read() as db:
            member(db, actor, project)
            rows = db.execute(
                """SELECT kind,data FROM entities WHERE rowid IN (
                SELECT max(rowid) FROM entities WHERE project_id=? AND kind IN ('contract','handoff')
                GROUP BY kind,coalesce(json_extract(data,'$.contract_id'),json_extract(data,'$.task_id'))
                ) ORDER BY rowid DESC LIMIT 101""",
                (project,),
            ).fetchall()
            notes = []
            for kind, raw in rows[:100]:
                item = json.loads(raw)
                if kind == "contract":
                    notes.extend(
                        [
                            "",
                            f"{item['title']} · {item['contract_id']} v{item['version']} · {item['owner']}",
                            item["sha256"],
                            item["summary"],
                            item["fixture"],
                        ]
                    )
                else:
                    notes.extend(
                        [
                            "",
                            f"{item['task_id']} · revision {item['task_revision']} · {item['created_at']}",
                            item["text"],
                        ]
                    )
            if len(rows) > 100:
                notes.append(
                    "Only the 100 most recent contracts and task checkpoints are included. Retrieve earlier records separately."
                )
            return {"notes": redact(notes)}

    @app.put("/api/event")
    def configure(project: Identifier, actor: Human, request: Request, body: Configure):
        with store.transaction() as db:
            row, _ = _begin(db, project, actor, request, body)
            updated = body.plan.model_dump(mode="json")
            before = row["plan"]
            for aid in (body.plan.owner, body.plan.backup):
                entity(db, project, "agent", aid)
            if any(before[k] != updated[k] for k in ("day", "starts", "deadline", "milestones")):
                row["completed"] = [
                    m["time"]
                    for m in updated["milestones"]
                    if before["day"] == updated["day"]
                    and m in before["milestones"]
                    and m["time"] in row["completed"]
                ]
                row["mode"] = "schedule"
                row["exceptions"] = {}
            if not updated["enabled"]:
                row["mode"] = "schedule"
                row["exceptions"] = {}
            row["plan"] = updated
            return _write(
                db,
                project,
                actor,
                row,
                "updated",
                reason=body.reason,
                enabled=updated["enabled"],
                owner=updated["owner"],
                backup=updated["backup"],
            )

    @app.post("/api/event/milestone")
    def mark(project: Identifier, actor: Human, request: Request, body: MilestoneUpdate):
        with store.transaction() as db:
            row, _ = _begin(db, project, actor, request, body)
            step = next((m for m in row["plan"]["milestones"] if m["time"] == body.time), None)
            if not step:
                raise HubError(404, "Milestone not found")
            row["completed"] = [t for t in row["completed"] if t != body.time]
            if body.completed:
                row["completed"].append(body.time)
            return _write(
                db,
                project,
                actor,
                row,
                "milestone",
                title=step["title"],
                exit=step["exit"],
                completed=body.completed,
            )

    @app.post("/api/event/freeze")
    def freeze(project: Identifier, actor: Human, request: Request, body: Freeze):
        with store.transaction() as db:
            row, _ = _begin(db, project, actor, request, body)
            if not row["plan"]["enabled"]:
                raise HubError(409, "Activate the event first")
            if _summary(row)["closed"]:
                raise HubError(409, "The deadline has passed")
            row["mode"] = body.mode
            row["exceptions"] = {}
            return _write(db, project, actor, row, "freeze", mode=body.mode, reason=body.reason)

    @app.post("/api/event/exception")
    def exception(project: Identifier, actor: Human, request: Request, body: ExceptionRequest):
        with store.transaction() as db:
            row, _ = _begin(db, project, actor, request, body)
            status = _summary(row)
            if not status["frozen"] or status["closed"] or not status["started"]:
                raise HubError(409, "Exceptions apply only during the active freeze")
            task = entity(db, project, "task", body.task_id)
            if task["revision"] != body.task_revision or task["status"] in {"cancelled", "done"}:
                raise HubError(409, "Choose a current task")
            if body.grant:
                if not task["owner"]:
                    raise HubError(409, "Assign an owner before requesting an exception")
                row["exceptions"][body.task_id] = dict(
                    scope=_scope(task), reason=body.reason, by=actor.id, at=now()
                )
            else:
                row["exceptions"].pop(body.task_id, None)
            return _write(
                db,
                project,
                actor,
                row,
                "exception",
                task_id=body.task_id,
                reason=body.reason,
                grant=body.grant,
            )

    @app.post("/api/event/release")
    def release(project: Identifier, actor: Human, request: Request, body: Release):
        with store.transaction() as db:
            row, who = _begin(db, project, actor, request, body, lead=False)
            status = _summary(row)
            if not status["enabled"] or not status["started"] or status["closed"]:
                raise HubError(409, "Release authorization requires an active event")
            tasks = {t["id"]: t for t in entities(db, project, "task")}
            candidate = next(
                (r for r in _queue(db, project, row, tasks) if r["task_id"] == body.task_id), None
            )
            if (
                not candidate
                or body.review_id != candidate["review_id"]
                or body.inspected_revision != candidate["revision"]
            ):
                raise HubError(409, "Check the latest task and approved revision")
            if who != candidate["owner"]:
                raise HubError(
                    403, "Only the assigned independent human merge owner may record a decision"
                )
            if body.disposition == "authorize" and candidate["blockers"]:
                raise HubError(409, "Resolve the release checks first")
            result = save(
                db,
                project,
                "release",
                dict(
                    id=new_id("release"),
                    at=now(),
                    actor=actor.id,
                    owner=who,
                    revision=body.inspected_revision,
                    task_id=body.task_id,
                    review_id=body.review_id,
                    disposition=body.disposition,
                    note=body.reason,
                ),
            )
            return _write(
                db,
                project,
                actor,
                row,
                "release",
                task_id=body.task_id,
                revision=body.inspected_revision,
                review_id=body.review_id,
                release_id=result["id"],
                owner=who,
                disposition=body.disposition,
                note=body.reason,
            )
