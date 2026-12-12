"""Identify project members by their stable agent ID, never by a provider or display role."""

import json

from .store import ROSTER, Actor, HubError, emit, entity, now, save

JAYUS = "jayus-reviewer"
REVIEWER = JAYUS  # Compatibility for integrations using the original stable identifier.
OLD_ROLES = {
    "bryce-backend": "Backend, persistence, and integration",
    "nicholas-frontend": "Frontend, user experience, and client integration",
    "vihaan-orchestrator": "Planning, architecture, and milestone review",
    JAYUS: "Code review and quality assurance",
}


def member(db, actor: Actor, project_id: str) -> str:
    """Resolve the authenticated team member and enforce the project boundary."""
    if actor.project_id is not None and actor.project_id != project_id:
        raise HubError(403, "Credential belongs to another project")
    if actor.role == "agent" and actor.project_id == project_id and actor.id == actor.agent_id:
        agent_id = actor.id
    elif actor.role in {"admin", "member"} and actor.agent_id:
        human = db.execute("SELECT agent_id, role FROM humans WHERE id = ?", (actor.id,)).fetchone()
        if not human or human[0] != actor.agent_id or human[1] != actor.role:
            raise HubError(403, "Unknown team member")
        agent_id = actor.agent_id
    else:
        raise HubError(403, "Use a human session or a project MCP credential")
    entity(db, project_id, "agent", agent_id)
    return agent_id


def initial_agent(agent_id: str, name: str, client: str, role: str) -> dict:
    return {
        "id": agent_id,
        "name": name,
        "client": client,
        "role": role,
        "model": "",
        "mode": "manual",
        "paused": False,
        "last_seen": None,
        "device_id": None,
        "git": None,
        "capabilities": None,
        "client_version": "",
        "blocker": "",
        "device_connected": False,
        "session_id": None,
    }


def ensure_team(db) -> None:
    """Provision missing Jayus records and upgrade stock profiles without touching credentials."""
    if not db.execute("SELECT 1 FROM humans LIMIT 1").fetchone():
        return
    existing = db.execute(
        "SELECT id, role, agent_id FROM humans WHERE id = 'jayus' OR agent_id = ?",
        (JAYUS,),
    ).fetchall()
    if existing:
        if len(existing) != 1 or tuple(existing[0]) != ("jayus", "member", JAYUS):
            raise HubError(409, "Resolve conflicting Jayus identity before upgrading")
    else:
        db.execute("INSERT INTO humans VALUES ('jayus', 'Jayus', 'member', ?)", (JAYUS,))
    for (pid,) in db.execute("SELECT id FROM projects").fetchall():
        for entry in ROSTER:
            aid, _, client, role = entry
            row = db.execute(
                "SELECT data FROM entities WHERE project_id=? AND kind='agent' AND id=?", (pid, aid)
            ).fetchone()
            if not row:
                if aid == JAYUS:
                    save(db, pid, "agent", initial_agent(*entry))
                    emit(db, pid, "agent.provisioned", "system", agent_id=aid)
                continue
            current = json.loads(row[0])
            updates = {}
            if current.get("role") == OLD_ROLES.get(aid):
                updates["role"] = role
            if aid == JAYUS and current.get("client") != client:
                updates["client"] = client
            if updates:
                save(db, pid, "agent", current | updates)
                emit(db, pid, "agent.updated", "system", agent_id=aid, fields=list(updates))
    # A verified browser session is not proof of a local engineering environment.
    for row in db.execute(
        """SELECT id,project_id,data FROM setup_devices WHERE owner='jayus' AND agent_id=?
        AND revoked_at IS NULL AND json_extract(data,'$.answers.interface')='browser'""",
        (JAYUS,),
    ).fetchall():
        data = json.loads(row["data"])
        data["answers"]["interface"] = ""
        data["step"] = 0
        if "last_verified" in data:
            data["browser_last_verified"] = data.pop("last_verified")
        stamp = now()
        change = dict(at=stamp, action="Claude Code setup required for engineering")
        data["history"] = ([change] + data.get("history", []))[:30]
        db.execute(
            "UPDATE setup_devices SET data=?,updated_at=? WHERE id=?",
            (json.dumps(data), stamp, row["id"]),
        )
        emit(db, row["project_id"], "setup.changed", "jayus")
