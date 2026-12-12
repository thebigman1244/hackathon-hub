"""Project-specific native work availability and private event morning reports.

Use only first-party runner limit signals and explicit human reports. Reset times
are reminders to check the account again, never authorization for another turn.
"""

import json
from datetime import UTC
from typing import Annotated, Literal

from fastapi import Depends, Request
from pydantic import AwareDatetime, Field, field_validator, model_validator

from .membership import member
from .models import Identifier, Payload
from .store import Actor, HubError, emit, entities, now, redact, save

CHECKS = {
    "rules": "Confirm event rules, AI policy, reuse permissions and schedule.",
    "account": "Sign in to your native account and verify billing and extra usage settings.",
    "limits": "Check actual allowance and reset windows in your account.",
    "repository": "Confirm repository access and a clean, separate task branch.",
    "identity": "Use MCP whoami to verify your identity and project.",
    "skills": "Check your client, selected skills and active hooks in the current workspace.",
    "network": "Reach the Mac Hub through an approved route and confirm the fallback path.",
    "deploy": "Confirm the deploy target, release owner and backup.",
    "recovery": "Locate the latest recovery checkpoint and offline contract copy.",
    "submission": "Confirm submission requirements, deadline and rehearsal plan.",
}

Quantity = Annotated[float, Field(ge=0, le=10**15, allow_inf_nan=False, strict=True)]


class Limit(Payload):
    scope: Literal["session", "weekly", "model"]
    model: str = Field(default="", max_length=128, pattern=r"^[a-zA-Z0-9_./:-]*$")
    unit: Literal["percent", "tokens", "messages", "requests", "credits"]
    remaining: Quantity | None = None
    total: Quantity | None = None
    reset_at: AwareDatetime | None = None

    @field_validator("reset_at", mode="before")
    @classmethod
    def reset_string(cls, value):
        if value is not None and (not isinstance(value, str) or "T" not in value):
            raise ValueError("Supply an ISO reset time with a UTC offset")
        return value

    @model_validator(mode="after")
    def validate_report(self):
        if (self.scope == "model") != bool(self.model) or redact(self.model) != self.model:
            raise ValueError("Use a public model identifier only for a model window")
        if self.remaining is None and self.total is None and self.reset_at is None:
            raise ValueError("Enter a known value or omit this window")
        if self.unit == "percent" and ((self.remaining or 0) > 100 or self.total not in (100, None)):
            raise ValueError("Enter remaining percentage from 0 to 100")
        if self.total is not None and self.remaining is not None and self.remaining > self.total:
            raise ValueError("Remaining cannot exceed the limit")
        if self.reset_at is not None:
            try:
                self.reset_at = self.reset_at.astimezone(UTC)
            except OverflowError as exc:
                raise ValueError("Reset time is outside the supported range") from exc
        return self


class Report(Payload):
    revision: int = Field(ge=0, strict=True)
    availability: Literal["unknown", "available", "unavailable"] | None = None
    limits: list[Limit] | None = Field(default=None, max_length=3)
    checked: list[Identifier] | None = Field(default=None, max_length=len(CHECKS))
    confirm_resumed: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def complete(self):
        if self.checked is not None and (
            len(set(self.checked)) != len(self.checked) or set(self.checked) - CHECKS.keys()
        ):
            raise ValueError("Choose distinct checklist items")
        if self.limits is not None and len({row.scope for row in self.limits}) != len(self.limits):
            raise ValueError("Report each active window once")
        if (self.limits is None) != (self.availability is None):
            raise ValueError("Submit availability with the active limits")
        if self.limits is None and (self.confirm_resumed or self.checked is None):
            raise ValueError("Submit the checklist or a complete availability report")
        return self


def _record(db, pid, aid):
    row = db.execute(
        "SELECT data FROM entities WHERE project_id=? AND kind='capacity' AND id=?", (pid, aid)
    ).fetchone()
    if row:
        return json.loads(row[0])
    return dict(
        id=aid,
        revision=0,
        availability="unknown",
        limits=[],
        checked={},
        reported_at=None,
        limited_at=None,
    )


def _limited(record):
    return bool(
        record["limited_at"]
        or any(row["remaining"] == 0 or row["total"] == 0 for row in record["limits"])
    )


def _availability(record):
    return "unavailable" if _limited(record) else record["availability"]


def unavailable(db, pid, aid) -> bool:
    """Only native routing. No edits to optional provider credentials or settings."""
    return _availability(_record(db, pid, aid)) == "unavailable"


def _write(db, pid, record):
    record["revision"] += 1
    save(db, pid, "capacity", record)
    # Avoid private allowance values, reset timestamps, and individual checks in the feed.
    emit(db, pid, "capacity.changed", record["id"])


def hold(db, pid, aid):
    """Record a runner limit without inferring remaining quantities or reset times."""
    record = _record(db, pid, aid)
    record["limited_at"] = now()
    _write(db, pid, record)


def _response(db, pid, aid):
    records = {r["id"]: r for r in entities(db, pid, "capacity")}
    own = records[aid] if aid in records else _record(db, pid, aid)
    team = [
        dict(
            id=a["id"], availability=_availability(records[a["id"]]) if a["id"] in records else "unknown"
        )
        for a in entities(db, pid, "agent")
    ]
    return dict(own=own, team=team, checks=CHECKS)


def register_http(app, store, human):
    Human = Annotated[Actor, Depends(human)]

    def owner(db, request, actor, project):
        if actor.role not in {"admin", "member"} or request.headers.get("X-Hub-Actor") != actor.id:
            raise HubError(409, "Confirm your signed-in account before checking personal capacity")
        return member(db, actor, project)

    @app.get("/api/capacity")
    def read(request: Request, project: Identifier, actor: Human):
        with store.read() as db:
            return _response(db, project, owner(db, request, actor, project))

    @app.put("/api/capacity")
    def update(request: Request, project: Identifier, actor: Human, body: Report):
        with store.transaction() as db:
            aid = owner(db, request, actor, project)
            record = _record(db, project, aid)
            if record["revision"] != body.revision:
                raise HubError(409, "Another update arrived. Reload the current report before saving.")
            stamp = now()
            if body.limits is not None:
                limited_before = _limited(record)
                record.update(
                    limits=[row.model_dump(mode="json") for row in body.limits],
                    availability=body.availability,
                    reported_at=stamp,
                )
                if body.confirm_resumed:
                    record["limited_at"] = None
                if limited_before and not _limited(record) and not body.confirm_resumed:
                    raise HubError(
                        409, "Confirm renewed access in your account before clearing a limit."
                    )
            if body.checked is not None:
                record["checked"] = {k: record["checked"].get(k, stamp) for k in body.checked}
            _write(db, project, record)
            return _response(db, project, aid)
