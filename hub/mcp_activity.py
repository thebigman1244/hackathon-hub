import json
import sqlite3

from .store import Actor, Store, age_ms, emit, now, save


def mcp_last_seen(db: sqlite3.Connection, project_id: str, agent_id: str) -> str | None:
    return db.execute(
        """SELECT MAX(json_extract(data, '$.last_at')) FROM entities
           WHERE project_id = ? AND id = ? AND kind IN ('mcp_contact', 'mcp_usage')""",
        (project_id, agent_id),
    ).fetchone()[0]


def record_mcp_contact(store: Store, actor: Actor) -> None:
    if not actor.project_id:
        return
    project_id = actor.project_id
    with store.read() as db:
        last = mcp_last_seen(db, project_id, actor.id)
    if last and age_ms(last) < 10_000:
        return
    with store.transaction() as db:
        last = mcp_last_seen(db, project_id, actor.id)
        if not last or age_ms(last) >= 10_000:
            save(db, project_id, "mcp_contact", {"id": actor.id, "last_at": now()})
            emit(db, project_id, "activity.reported", actor.id)


def mcp_summary(db: sqlite3.Connection, project_id: str, agent_id: str) -> dict:
    row = db.execute(
        "SELECT data FROM entities WHERE project_id = ? AND kind = 'mcp_usage' AND id = ?",
        (project_id, agent_id),
    ).fetchone()
    if row is not None:
        data = json.loads(row[0])
        del data["id"]
        return data
    return {
        "calls": 0,
        "errors": 0,
        "last_tool": None,
        "last_at": None,
        "last_duration_ms": None,
        "last_outcome": None,
    }


def record_mcp_call(
    store: Store, actor: Actor, name: str, failed: bool, duration_ms: float, retrieved: int | None = None
) -> None:
    project_id = actor.project_id
    if not project_id:
        return
    with store.transaction() as db:
        data = mcp_summary(db, project_id, actor.id)
        data["timed_calls"] = data.get("timed_calls", 0) + 1
        data["service_ms"] = data.get("service_ms", 0) + round(duration_ms, 2)
        if retrieved is not None and not failed:
            if name in {"skill_search", "skill_load", "task_resume"}:
                data["guidance_bytes"] = data.get("guidance_bytes", 0) + retrieved
                data["guidance_reads"] = data.get("guidance_reads", 0) + 1
            data["retrievals"] = data.get("retrievals", 0) + 1
            data["retrieved_bytes"] = data.get("retrieved_bytes", 0) + retrieved
        data.update(
            id=actor.id,
            calls=data["calls"] + 1,
            errors=data["errors"] + int(failed),
            last_tool=name,
            last_at=now(),
            last_duration_ms=round(duration_ms, 1),
            last_outcome="failed" if failed else "completed",
        )
        save(db, project_id, "mcp_usage", data)
        emit(db, project_id, "activity.reported", actor.id)
