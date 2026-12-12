from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from .coordination import project_scope
from .mcp_activity import mcp_summary
from .models import Identifier, Payload
from .store import Actor, HubError, Store, after, digest, emit, entities, entity, new_id, now

Source = Literal["codex", "claude"]
EventKind = Literal[
    "session_started",
    "session_ended",
    "turn_started",
    "turn_completed",
    "turn_finished",
    "turn_failed",
    "tool_started",
    "tool_completed",
    "tool_failed",
    "usage_reported",
]
ToolKind = Literal["command", "file_read", "file_edit", "search", "mcp", "agent", "other"]
TokenCount = Annotated[int, Field(strict=True, ge=0, le=10_000_000_000)]
Duration = Annotated[float, Field(strict=True, ge=0, le=86_400_000, allow_inf_nan=False)]

RECENT_EVENT_LIMIT = 60
CREDENTIAL_AGE = timedelta(days=30)
EARLIEST_EVENT = datetime(1970, 1, 1, tzinfo=UTC)


class ActivityUsage(Payload):
    input_tokens: TokenCount | None = None
    output_tokens: TokenCount | None = None
    cached_input_tokens: TokenCount | None = None
    cache_write_tokens: TokenCount | None = None
    reasoning_tokens: TokenCount | None = None
    total_tokens: TokenCount | None = None


class ActivityEvent(Payload):
    kind: EventKind
    at: AwareDatetime | None = None
    duration_ms: Duration | None = None
    tool: ToolKind | None = None

    @model_validator(mode="after")
    def check_tool(self):
        if self.tool is not None and not self.kind.startswith("tool_"):
            raise ValueError("Only tool events can specify a tool category")
        return self


class ActivityReport(Payload):
    source: Source
    batch_id: Identifier
    usage: ActivityUsage | None = None
    events: list[ActivityEvent] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def check_content(self):
        if not self.events and not (self.usage and self.usage.model_dump(exclude_none=True)):
            raise ValueError("Report at least one event or token count")
        return self


class ActivityCredential(Payload):
    agent_id: Identifier


def report_actor(db, token: str) -> Actor:
    if not token.startswith("hhub_activity_") or len(token) > 256:
        raise HubError(401, "Invalid, expired, or revoked activity credential")
    instant = now()
    credential = db.execute(
        """SELECT c.id, c.project_id, c.agent_id
           FROM activity_credentials c JOIN credentials parent ON parent.id = c.parent_id
           WHERE c.digest = ? AND c.revoked_at IS NULL AND c.expires_at > ?
             AND parent.revoked_at IS NULL AND parent.expires_at > ?""",
        (digest(token), instant, instant),
    ).fetchone()
    if credential is None:
        raise HubError(401, "Invalid, expired, or revoked activity credential")
    agent_id = credential["agent_id"]
    return Actor(agent_id, agent_id, "activity", credential["project_id"], agent_id, credential["id"])


def own_agent(actor: Actor, agent_id: str) -> None:
    if actor.role not in {"admin", "member"} or actor.agent_id != agent_id:
        raise HubError(403, "Only the participant can configure their activity sharing")


def revoke_sharing(db, project_id: str, agent_id: str) -> bool:
    return bool(
        db.execute(
            """UPDATE activity_credentials SET revoked_at = ?
               WHERE project_id = ? AND agent_id = ? AND revoked_at IS NULL""",
            (now(), project_id, agent_id),
        ).rowcount
    )


def safe_events(items: list[ActivityEvent], instant: str) -> list[dict]:
    maximum = datetime.fromisoformat(instant) + timedelta(minutes=5)
    records = []
    for item in items:
        if item.at is not None and not EARLIEST_EVENT <= item.at <= maximum:
            raise HubError(422, "Activity event time is outside the supported range")
        records.append(
            {
                "id": new_id("activity"),
                "kind": item.kind,
                "at": item.at.astimezone(UTC).isoformat(timespec="milliseconds") if item.at else instant,
                "duration_ms": item.duration_ms,
                "tool": item.tool,
            }
        )
    return records


class Activity:
    def __init__(self, store: Store):
        self.store = store

    def dashboard(self, actor: Actor, project_id: str | None) -> dict:
        with self.store.read() as db:
            project_id = project_scope(db, actor, project_id)
            instant = now()
            activation = db.execute("SELECT value FROM hub_settings WHERE key='activated_at'").fetchone()
            totals = {
                row["agent_id"]: row
                for row in db.execute(
                    "SELECT * FROM activity_totals WHERE project_id = ?", (project_id,)
                )
            }
            own_credential = db.execute(
                """SELECT c.expires_at FROM activity_credentials c
                   JOIN credentials parent ON parent.id = c.parent_id
                   WHERE c.project_id = ? AND c.agent_id = ?
                     AND c.revoked_at IS NULL AND c.expires_at > ?
                     AND parent.revoked_at IS NULL AND parent.expires_at > ?""",
                (project_id, actor.agent_id, instant, instant),
            ).fetchone()
            agents = []
            for agent in entities(db, project_id, "agent"):
                agent_id = agent["id"]
                record = totals.get(agent_id)
                is_own = actor.agent_id == agent_id
                usage = ActivityUsage().model_dump()
                if record:
                    usage.update(json.loads(record["usage"]))
                agents.append(
                    {
                        "agent_id": agent_id,
                        "source": record["source"] if record else None,
                        "last_reported_at": record["last_reported_at"]
                        if record and (not activation or record["last_reported_at"] > activation[0])
                        else None,
                        "credential_enabled": bool(own_credential) if is_own else None,
                        "credential_expires_at": own_credential["expires_at"]
                        if is_own and own_credential
                        else None,
                        "usage": usage,
                        "events": json.loads(record["recent_events"]) if record else [],
                        "mcp": mcp_summary(db, project_id, agent_id),
                    }
                )
            return {"project_id": project_id, "agents": agents}

    def issue(self, actor: Actor, project_id: str, agent_id: str) -> dict:
        own_agent(actor, agent_id)
        with self.store.transaction() as db:
            project_id = project_scope(db, actor, project_id)
            if entity(db, project_id, "agent", agent_id)["client"] not in ("codex", "claude"):
                raise HubError(403, "Native activity requires a supported native client")
            instant = now()
            parent = db.execute(
                """SELECT parent.id, parent.expires_at
                   FROM credentials session JOIN credentials parent ON parent.id = session.parent_id
                   WHERE session.id = ? AND session.role = 'session'
                     AND session.revoked_at IS NULL AND session.expires_at > ?
                     AND parent.role = 'human' AND parent.revoked_at IS NULL AND parent.expires_at > ?""",
                (actor.credential_id, instant, instant),
            ).fetchone()
            if parent is None:
                raise HubError(401, "The dashboard session has expired or been revoked")
            revoke_sharing(db, project_id, agent_id)
            expires_at = min(after(CREDENTIAL_AGE), parent["expires_at"])
            token = f"hhub_activity_{secrets.token_urlsafe(32)}"
            db.execute(
                """INSERT INTO activity_credentials (id, digest, project_id, agent_id, parent_id, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (new_id("cred"), digest(token), project_id, agent_id, parent["id"], expires_at),
            )
            emit(db, project_id, "activity.sharing_enabled", actor.id, agent_id=agent_id)
        return {"token": token, "expires_at": expires_at}

    def revoke(self, actor: Actor, project_id: str, agent_id: str) -> dict:
        own_agent(actor, agent_id)
        with self.store.transaction() as db:
            project_id = project_scope(db, actor, project_id)
            entity(db, project_id, "agent", agent_id)
            revoked = revoke_sharing(db, project_id, agent_id)
            if revoked:
                emit(db, project_id, "activity.sharing_disabled", actor.id, agent_id=agent_id)
        return {"revoked": revoked}

    def authenticate(self, token: str) -> Actor:
        with self.store.read() as db:
            return report_actor(db, token)

    def report(self, token: str, report: ActivityReport) -> dict:
        batch_digest = digest(report.batch_id)
        report_digest = digest(report.model_dump_json())
        with self.store.transaction() as db:
            reporter = report_actor(db, token)
            project_id = reporter.project_id
            agent_id = reporter.id
            agent = entity(db, project_id, "agent", agent_id)
            if report.source != agent["client"]:
                raise HubError(403, "Activity source does not match this participant's client")
            record = db.execute(
                """SELECT report_digest FROM activity_batches
                   WHERE project_id = ? AND agent_id = ? AND batch_digest = ?""",
                (project_id, agent_id, batch_digest),
            ).fetchone()
            if record:
                if record["report_digest"] != report_digest:
                    raise HubError(409, "Batch ID already used by a different activity report")
                return {"accepted": True, "duplicate": True}

            instant = now()
            previous = db.execute(
                "SELECT usage, recent_events FROM activity_totals WHERE project_id = ? AND agent_id = ?",
                (project_id, agent_id),
            ).fetchone()
            counts = json.loads(previous["usage"]) if previous else {}
            if report.usage:
                for field, amount in report.usage.model_dump(exclude_none=True).items():
                    count = counts.get(field, 0) + amount
                    if count > 2**53 - 1:
                        raise HubError(422, "Accumulated token count exceeds the supported range")
                    counts[field] = count
            recent = json.loads(previous["recent_events"]) if previous else []
            recent = list(reversed(safe_events(report.events, instant))) + recent
            recent.sort(key=lambda item: item["at"], reverse=True)
            db.execute(
                "INSERT INTO activity_batches VALUES (?, ?, ?, ?)",
                (project_id, agent_id, batch_digest, report_digest),
            )
            db.execute(
                """INSERT INTO activity_totals
                       (project_id, agent_id, source, last_reported_at, usage, recent_events)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(project_id, agent_id) DO UPDATE SET
                       last_reported_at = excluded.last_reported_at,
                       usage = excluded.usage,
                       recent_events = excluded.recent_events""",
                (
                    project_id,
                    agent_id,
                    report.source,
                    instant,
                    json.dumps(counts),
                    json.dumps(recent[:RECENT_EVENT_LIMIT]),
                ),
            )
            emit(db, project_id, "activity.reported", agent_id, agent_id=agent_id)
        return {"accepted": True, "duplicate": False}
