"""Owner-only setup records and outbound device pairing."""

import io
import json
import secrets
import zipfile
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, Request, Response
from pydantic import Field, field_validator

from . import setup_checks, venice
from .coordination import project_by_id
from .hosting import current_mcp
from .membership import member
from .models import Identifier, Payload
from .setup_profiles import (
    LOCAL,
    OPTIONAL_LOCAL,
    PROBLEMS,
    ROLES,
    RULES,
    VERSION,
    describe,
    discovery_tools,
    fingerprint,
    requirements,
    revisions,
)
from .skills import REGISTRY
from .store import Actor, HubError, after, digest, emit, entities, entity, issue, new_id, now, redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS setup_devices(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
 owner TEXT NOT NULL REFERENCES humans(id), agent_id TEXT NOT NULL,
 data TEXT NOT NULL CHECK(json_valid(data)), updated_at TEXT NOT NULL,
 revoked_at TEXT, pair_hash TEXT UNIQUE, pair_until TEXT,
 pair_parent TEXT REFERENCES credentials(id),
 device_hash TEXT UNIQUE, device_until TEXT, parent_id TEXT REFERENCES credentials(id),
 agent_credential TEXT REFERENCES credentials(id)
);
CREATE INDEX IF NOT EXISTS setup_member ON setup_devices(project_id,owner,updated_at);
"""


class Clean(Payload):
    @field_validator("*", check_fields=False)
    @classmethod
    def safe(cls, value):
        if isinstance(value, str) and (not value.isprintable() or redact(value) != value):
            raise ValueError("Use plain text without credentials")
        return value


class Create(Clean):
    name: str = Field(min_length=1, max_length=60, pattern=r"\S")


OS = Literal["macos", "windows", "linux", "wsl", ""]
Arch = Annotated[str, Field(max_length=40, pattern=r"^[a-zA-Z0-9_. -]*$")]
Directory = Annotated[str, Field(max_length=400)]


class Preferences(Clean):
    os: OS = ""
    arch: Arch = ""
    interface: Literal["cli", "editor", ""] = ""
    client_installed: bool | None = None
    authenticated: bool | None = None
    git_installed: bool | None = None
    python_installed: bool | None = None
    cloned: bool | None = None
    workspace: Directory = ""
    options: list[Identifier] = Field(default_factory=list, max_length=12)


class Patch(Preferences):
    step: int = Field(default=0, ge=0, le=5)


class Pair(Payload):
    code: str = Field(max_length=128)


class Evidence(Payload):
    status: Literal[
        "missing",
        "installed",
        "configured",
        "awaiting_activation",
        "verified",
        "unsupported",
        "failed",
        "manual",
        "unavailable",
        "outdated",
    ]
    code: str = Field("", pattern=r"^[a-z_0-9]{0,48}$")
    version: str = Field("", pattern=r"^[a-zA-Z0-9_.+-]{0,64}$")


class Report(Clean):
    version: Identifier
    os: Literal["macos", "windows", "linux", "wsl"]
    arch: Arch
    workspace: Directory
    checks: dict[Identifier, Evidence] = Field(max_length=12, min_length=1)


@lru_cache(maxsize=1)
def archive():
    folder = Path(__file__).parent / "setup_client"
    skill = folder / "SKILL.md"
    if not skill.exists():
        skill = folder.parents[1] / "guidance/hackathon-hub-saver/SKILL.md"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as package:
        for file in [
            folder / name for name in ("__main__.py", "native.py", "runtime.py", "workspace.py")
        ] + [skill]:
            package.writestr(
                zipfile.ZipInfo(file.name), file.read_bytes(), compress_type=zipfile.ZIP_DEFLATED
            )
    return stream.getvalue()


def profile(db, pid, aid, url):
    if aid not in ROLES:
        raise HubError(403, "No setup profile assigned")
    client, focus, options = ROLES[aid]
    return dict(
        agent_id=aid,
        client=client,
        role=entity(db, pid, "agent", aid)["role"],
        focus=focus,
        version=VERSION,
        options=[dict(id=k, title=RULES[k][1], description=RULES[k][2]) for k in options],
        repo_url=project_by_id(db, pid).get("repo_url") or "",
        mcp_url=current_mcp(url),
    )


def local(row, p, data):
    a = data["answers"]
    _, selected = requirements(p, a)
    return dict(
        device_id=row["id"],
        project_id=row["project_id"],
        agent_id=p["agent_id"],
        client=p["client"],
        repo_url=p["repo_url"],
        mcp_url=p["mcp_url"],
        workspace=a["workspace"],
        os=a["os"],
        arch=a["arch"],
        options=selected,
        pins={k.lower(): v[2] for k, v in REGISTRY.items() if k.lower() in selected},
        tools=discovery_tools(p["agent_id"]),
        version=fingerprint(p["version"], row["id"], revisions(p, a), selected),
    )


def valid(db, cid):
    return bool(
        cid
        and db.execute(
            "SELECT 1 FROM credentials WHERE id=? AND revoked_at IS NULL AND expires_at>?", (cid, now())
        ).fetchone()
    )


def paired(db, row):
    return bool(row["device_hash"] and row["device_until"] > now() and valid(db, row["parent_id"]))


def view(db, row, p, actor, default_url):
    data = json.loads(row["data"])
    # Team summaries describe the device's paired network path. The device owner
    # must pair on this origin before launching the helper with its scoped record.
    paired_url = data.get("paired_mcp_url", default_url)
    if actor is None:
        p = {**p, "mcp_url": paired_url}
    other_path = paired(db, row) and paired_url != p["mcp_url"]
    connected = paired(db, row) and not other_path
    if not valid(db, row["agent_credential"]):
        for k in ("registration", "activation", "mcp"):
            if k in data["checks"]:
                data["checks"][k]["status"] = "outdated"
    opts = data["answers"]["options"]
    provider = venice.status(db, actor) if actor and "venice" in opts else None
    concise = "caveman" in opts and any(
        r["id"] == row["agent_id"] and r["enabled"] for r in entities(db, row["project_id"], "concise")
    )
    rows, status = describe(p, data, connected, provider, concise)
    return dict(
        id=row["id"],
        name=data["name"],
        answers=data["answers"],
        step=data["step"],
        paired=connected,
        paired_elsewhere=other_path,
        revoked=bool(row["revoked_at"]),
        updated_at=row["updated_at"],
        last_verified=data.get("last_verified"),
        status="outdated" if row["revoked_at"] else status,
        requirements=rows,
        history=data["history"],
        diagnostics=data.get("diagnostics", {}),
    )


def lookup(db, pid, owner, did):
    row = db.execute(
        "SELECT * FROM setup_devices WHERE id=? AND project_id=? AND owner=?", (did, pid, owner)
    ).fetchone()
    if not row:
        raise HubError(404, "Device not found")
    if row["revoked_at"]:
        raise HubError(409, "Register a new device after revocation")
    return row


def write(db, row, data, action, evidence=False, p=None):
    stamp = now()
    if evidence:
        current = db.execute("SELECT * FROM setup_devices WHERE id=?", (row["id"],)).fetchone()
        if valid(db, current["agent_credential"]):
            if describe(p, data, paired(db, current))[1] == "verified":
                data["last_verified"] = stamp
    if action:
        data["history"] = ([dict(at=stamp, action=action)] + data["history"])[:30]
    db.execute(
        "UPDATE setup_devices SET data=?,updated_at=? WHERE id=?", (json.dumps(data), stamp, row["id"])
    )
    if action:
        emit(db, row["project_id"], "setup.changed", row["owner"])


def retire(db, row):
    db.execute(
        "UPDATE credentials SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
        (now(), row["agent_credential"]),
    )
    db.execute("UPDATE setup_devices SET agent_credential=NULL WHERE id=?", (row["id"],))


def revoke(db, row):
    retire(db, row)
    db.execute(
        "UPDATE setup_devices SET revoked_at=?,device_hash=NULL,pair_hash=NULL WHERE id=?",
        (now(), row["id"]),
    )
    write(db, row, json.loads(row["data"]), "Device revoked")


def verify(actor, store, url, did, active_skill=None):
    with store.transaction() as db:
        aid = member(db, actor, actor.project_id)
        row = db.execute(
            "SELECT * FROM setup_devices WHERE id=? AND project_id=? AND agent_id=? AND agent_credential=? AND revoked_at IS NULL",
            (did, actor.project_id, aid, actor.credential_id),
        ).fetchone()
        if not row or not paired(db, row) or not valid(db, actor.credential_id):
            raise HubError(403, "Launch with this device’s paired credential")
        p = profile(db, actor.project_id, aid, url)
        data = json.loads(row["data"])
        if data.get("paired_mcp_url", url) != p["mcp_url"]:
            raise HubError(409, "Use the paired Hub address to confirm activation")
        stamps = revisions(p, data["answers"])
        data["checks"]["activation"] = dict(status="verified", at=now(), revision=stamps["activation"])
        action = "Device MCP call confirmed"
        if active_skill:
            check = data["checks"].get(active_skill, {})
            if (
                active_skill not in stamps
                or check.get("status") != "awaiting_activation"
                or check.get("revision") != stamps[active_skill]
                or not check.get("version")
                or check["at"] < after(-timedelta(days=7))
            ):
                raise HubError(
                    409, "Check the selected installation with the helper before reporting activation"
                )
            check["active_at"] = now()
            action = f"Paired session reported {active_skill} active"
        write(db, row, data, action, True, p)
        return dict(device_id=did, agent_id=aid, project_id=actor.project_id, activation="verified")


def register_http(app, store, human, url, mcp, limits):
    from hashlib import sha256

    Human = Annotated[Actor, Depends(human)]

    def own(db, actor, pid, did):
        aid = member(db, actor, pid)
        row = lookup(db, pid, actor.id, did)
        if aid != row["agent_id"]:
            raise HubError(403, "Member changed")
        return row, profile(db, pid, aid, url), json.loads(row["data"])

    @app.get("/api/setup")
    def center(project: Identifier, actor: Human):
        with store.read() as db:
            aid = member(db, actor, project)
            p = profile(db, project, aid, url)
            devices = []
            team = []
            for person in db.execute(
                "SELECT id,name,agent_id FROM humans WHERE role IS NOT NULL ORDER BY name"
            ):
                if person["agent_id"] not in ROLES or (
                    person["id"] != actor.id and actor.role != "admin"
                ):
                    continue
                mine = person["id"] == actor.id
                assigned = profile(db, project, person["agent_id"], url)
                current = []
                for row in db.execute(
                    "SELECT * FROM setup_devices WHERE owner=? AND project_id=? AND agent_id=? ORDER BY updated_at DESC",
                    (person["id"], project, person["agent_id"]),
                ):
                    if not mine and row["revoked_at"]:
                        continue
                    item = view(db, row, assigned, actor if mine else None, url)
                    if mine:
                        devices.append(item)
                    if not item["revoked"]:
                        current.append(item)
                best = next(
                    (d for d in current if d["status"] == "verified"), current[0] if current else None
                )
                required, unused = requirements(assigned, Preferences().model_dump())
                team.append(
                    dict(
                        name=person["name"],
                        agent_id=person["agent_id"],
                        status=best["status"] if best else "incomplete",
                        required=len(required),
                        verified=sum(
                            r["required"] and r["status"] == "verified" for r in best["requirements"]
                        )
                        if best
                        else 0,
                        last_verified=best["last_verified"] if best else None,
                    )
                )
            return dict(
                profile=p, devices=devices, team=team, helper_sha256=sha256(archive()).hexdigest()
            )

    @app.get("/api/setup/helper")
    def download(project: Identifier, actor: Human):
        with store.read() as db:
            member(db, actor, project)
        return Response(
            archive(),
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="hub-setup.pyz"'},
        )

    root = "/api/setup/devices"
    path = root + "/{did}"

    @app.post(root)
    def create(project: Identifier, actor: Human, body: Create):
        limits.check("new-device:" + actor.id, 12)
        with store.transaction() as db:
            aid = member(db, actor, project)
            p = profile(db, project, aid, url)
            did = new_id("dev")
            data = dict(
                name=body.name.strip(),
                answers=Preferences().model_dump(),
                step=0,
                history=[],
                checks={},
                version=VERSION,
            )
            db.execute(
                "INSERT INTO setup_devices(id,owner,project_id,agent_id,data,updated_at) VALUES(?,?,?,?,?,?)",
                (did, actor.id, project, aid, json.dumps(data), now()),
            )
            write(db, lookup(db, project, actor.id, did), data, "Setup started")
            return view(db, lookup(db, project, actor.id, did), p, actor, url)

    @app.patch(path)
    def change(project: Identifier, did: Identifier, actor: Human, body: Patch):
        with store.transaction() as db:
            row, p, data = own(db, actor, project, did)
            patch = body.model_dump(exclude_unset=True)
            data["step"] = patch.pop("step", data["step"])
            a = data["answers"] | patch
            if not set(a["options"]) <= set(ROLES[p["agent_id"]][2]) or len(set(a["options"])) != len(
                a["options"]
            ):
                raise HubError(422, "Choose only assigned integrations")
            changed = [key for key in a if a[key] != data["answers"][key]]
            data["answers"] = a
            write(db, row, data, "Updated " + ", ".join(changed) if changed else "")
            return view(db, lookup(db, project, actor.id, did), p, actor, url)

    @app.delete(path)
    def remove(project: Identifier, did: Identifier, actor: Human):
        with store.transaction() as db:
            revoke(db, own(db, actor, project, did)[0])
        return {"revoked": True}

    @app.post(path + "/check")
    async def check(project: Identifier, did: Identifier, actor: Human):
        limits.check("setup-check:" + actor.id, 8)
        with store.read() as db:
            row, p, data = own(db, actor, project, did)
            if paired(db, row) and data.get("paired_mcp_url", url) != p["mcp_url"]:
                raise HubError(
                    409, "Run device checks at its paired address, or register a device for this path"
                )
        result = await setup_checks.run_checks(store, actor, project, mcp)
        with store.transaction() as db:
            row, p, data = own(db, actor, project, did)
            data["diagnostics"] = result
            data["checks"]["collaboration"] = dict(
                status="verified" if result and all(result.values()) else "failed",
                at=now(),
                revision=revisions(p, data["answers"])["collaboration"],
            )
            write(db, row, data, "Hub checks completed", True, p)
            return view(db, lookup(db, project, actor.id, did), p, actor, url)

    @app.post(path + "/pair")
    def code(project: Identifier, did: Identifier, actor: Human):
        limits.check("pair-code:" + actor.id, 10)
        with store.transaction() as db:
            row, p, data = own(db, actor, project, did)
            data["pair_mcp_url"] = p["mcp_url"]
            parent = db.execute(
                """SELECT h.id,h.expires_at FROM credentials s JOIN credentials h ON s.parent_id=h.id
    WHERE s.id=? AND h.subject=? AND s.role='session' AND h.role='human' AND h.revoked_at IS NULL AND h.expires_at>?""",
                (actor.credential_id, actor.id, now()),
            ).fetchone()
            if not parent:
                raise HubError(401, "Sign in again")
            secret = "hhub_pair_" + secrets.token_urlsafe(32)
            expires = min(parent["expires_at"], after(timedelta(minutes=5)))
            db.execute(
                "UPDATE setup_devices SET pair_hash=?,pair_until=?,pair_parent=? WHERE id=?",
                (digest(secret), expires, parent["id"], did),
            )
            write(db, row, data, "Pairing code requested")
            return dict(code=secret, expires_at=expires)

    helper = "/api/setup/helper/"

    @app.post(helper + "pair")
    def pair(request: Request, body: Pair):
        limits.check("pair-redeem:" + (request.client.host if request.client else "unknown"), 30)
        with store.transaction() as db:
            row = db.execute(
                "SELECT * FROM setup_devices WHERE pair_hash=? AND pair_until>? AND revoked_at IS NULL",
                (digest(body.code), now()),
            ).fetchone()
            if not row or not valid(db, row["pair_parent"]):
                raise HubError(401, "Request a fresh pairing code")
            expires = db.execute(
                "SELECT expires_at FROM credentials WHERE id=?", (row["pair_parent"],)
            ).fetchone()[0]
            p = profile(db, row["project_id"], row["agent_id"], url)
            data = json.loads(row["data"])
            if data.pop("pair_mcp_url", p["mcp_url"]) != p["mcp_url"]:
                raise HubError(409, "Use the address where you requested the pairing code")
            data["paired_mcp_url"] = p["mcp_url"]
            token = "hhub_device_" + secrets.token_urlsafe(32)
            retire(db, row)
            db.execute(
                """UPDATE setup_devices SET pair_hash=NULL,parent_id=pair_parent,device_hash=?,device_until=? WHERE id=?""",
                (digest(token), min(expires, after(timedelta(days=30))), row["id"]),
            )
            data["checks"].clear()
            data.pop("diagnostics", None)
            write(db, row, data, "Helper paired")
            return dict(token=token, profile=local(row, p, data))

    def machine(db, request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not token.startswith("hhub_device_") or len(token) > 120:
            raise HubError(401, "Pair this device")
        row = db.execute(
            """SELECT d.* FROM setup_devices d JOIN humans h ON d.owner=h.id AND d.agent_id=h.agent_id WHERE device_hash=? AND d.revoked_at IS NULL""",
            (digest(token),),
        ).fetchone()
        if not row or not paired(db, row):
            raise HubError(401, "Device expired or revoked. Pair again")
        limits.check("device:" + row["id"], 60)
        p = profile(db, row["project_id"], row["agent_id"], url)
        data = json.loads(row["data"])
        if data.get("paired_mcp_url", url) != p["mcp_url"]:
            raise HubError(409, "Use the paired Hub address or pair this device on the new network path")
        return row, p, data

    @app.post(helper + "profile")
    def get_profile(request: Request):
        with store.read() as db:
            return local(*machine(db, request))

    @app.post(helper + "revoke")
    def rollback(request: Request):
        with store.transaction() as db:
            revoke(db, machine(db, request)[0])
        return {"revoked": True}

    @app.post(helper + "provision")
    def provision(request: Request):
        with store.transaction() as db:
            row, p, data = machine(db, request)
            limits.check("rotate:" + row["id"], 6)
            retire(db, row)
            token = issue(
                db, "agent", row["agent_id"], row["project_id"], row["device_until"], row["parent_id"]
            )
            db.execute(
                "UPDATE setup_devices SET agent_credential=(SELECT id FROM credentials WHERE digest=?) WHERE id=?",
                (digest(token), row["id"]),
            )
            for check in data["checks"].values():
                check.pop("active_at", None)
            for k in ("activation", "registration", "mcp"):
                data["checks"].pop(k, None)
            write(db, row, data, "Device MCP access issued")
            return dict(agent_token=token, expires_at=row["device_until"])

    @app.post(helper + "report")
    def report(request: Request, body: Report):
        with store.transaction() as db:
            row, p, data = machine(db, request)
            spec = local(row, p, data)
            if spec["version"] != body.version:
                raise HubError(409, "Settings changed. Recheck from the helper")
            allowed = set(LOCAL) | set(OPTIONAL_LOCAL).intersection(spec["options"])
            if not set(body.checks) <= allowed:
                raise HubError(422, "Unexpected check")
            a = data["answers"]
            a.update(os=body.os, arch=body.arch, workspace=body.workspace)
            stamps = revisions(p, a)
            for key, result in body.checks.items():
                if result.code and result.code not in PROBLEMS:
                    raise HubError(422, "Unknown diagnostic code")
                check = result.model_dump()
                if key == "registration" and check["status"] == "verified":
                    check["status"] = "configured"
                old = data["checks"].get(key, {})
                if key in ("saver", "ponytail"):
                    if check["status"] == "verified":
                        raise HubError(422, "Confirm activation inside the paired client")
                    if (
                        check["status"] == "awaiting_activation"
                        and old.get("revision") == stamps[key]
                        and old.get("version") == check["version"]
                    ):
                        check["active_at"] = old.get("active_at")
                if key == "client" and old.get("version") != check["version"]:
                    data["checks"].pop("activation", None)
                data["checks"][key] = dict(**check, at=now(), revision=stamps[key])
            data["version"] = VERSION
            write(db, row, data, "Local checks received", True, p)
            return {"accepted": True}
