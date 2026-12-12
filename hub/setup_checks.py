"""Per-member onboarding diagnostics. Deliberately independent of provider and laptop probes."""

import base64
import hashlib
import sqlite3
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from mcp.server.fastmcp import FastMCP

from . import files, reviews, vault
from .coordination import Coordination, bootstrap, create_project, project_by_id
from .membership import member
from .models import MessageCreate, ProjectCreate, TaskCreate
from .setup_profiles import discovery_tools
from .store import Actor, HubError, Store, authenticate, entity

REQUIRED_TOOLS = frozenset(
    {
        "whoami",
        "get_project_state",
        "list_tasks",
        "send_message",
        "inbox_since",
        "acknowledge_message",
        "file_upload",
        "file_share",
        "file_download",
        "memory_search",
        "memory_read",
        "list_reviews",
        "get_review",
        "skill_guidance",
        "setup_verify",
    }
)
CHECK_NAMES = ("tasks", "messages", "files", "memory", "reviews")


def _authorize(store: Store, actor: Actor, project: str) -> str:
    # The route provides the authenticated human. Re-resolve membership before doing any work.
    if actor.role not in {"admin", "member"}:
        raise HubError(403, "Sign in to check this workspace")
    with store.read() as db:
        agent = member(db, actor, project)
        if (
            project_by_id(db, project)["id"] != project
            or entity(db, project, "agent", agent)["id"] != agent
        ):
            raise HubError(409, "Project membership needs administrator review")
        return agent


def _denied(action: Callable, status: int) -> bool:
    try:
        action()
    except HubError as exc:
        return exc.status == status
    return False


def _probe(action: Callable[[], bool]) -> bool:
    try:
        return action()
    except (HubError, OSError, sqlite3.Error, ValueError, KeyError, IndexError):
        # Do not expose SQL, credentials, paths or fixture content in diagnostics.
        return False


def _fixtures(directory: Path, agent_id: str) -> dict[str, bool]:
    # Never pass a production Store or credential into the fixture environment.
    store = Store(directory / "checks.sqlite3")
    store.initialize(demo=True)
    service = Coordination(store, demo=True)
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Setup diagnostics", "Bryce", 1)
        pid = project["id"]
        other = create_project(db, "bryce", ProjectCreate(name="Unshared fixture"))
        agents = {a["agent_id"]: authenticate(db, a["agent"], "agent") for a in accounts}
        humans = {a["agent_id"]: authenticate(db, a["human"], "human") for a in accounts}
    subject = agents[agent_id]
    peer = next(a for a in agents.values() if a.id != agent_id)
    author = humans["bryce-backend"]

    def tasks() -> bool:
        task = service.add_task(author, pid, TaskCreate(title="Diagnostic backlog item"))
        if service.list_tasks(subject, "backlog", None, 1) != [task]:
            return False
        if agent_id == "vihaan-orchestrator":
            return True
        work = service.add_task(
            author, pid, TaskCreate(title="Implementation fixture", owner=agent_id, status="ready")
        )
        claimed = service.claim(subject, work["id"], work["revision"])
        return claimed["owner"] == agent_id and claimed["status"] == "in_progress"

    def messages() -> bool:
        sent = service.send(subject, pid, MessageCreate(recipient=peer.id, body="Setup diagnostic"))
        page = service.inbox_since(peer, 0, 1)
        received = page["messages"][0]
        return (
            received["id"] == sent["id"]
            and bool(received["delivered_at"])
            and not received["acknowledged_at"]
            and bool(service.ack(peer, pid, sent["id"])["acknowledged_at"])
            and not service.inbox_since(peer, page["next_cursor"], 1)["messages"]
        )

    def artifacts() -> bool:
        content = b"Setup diagnostic\n"
        part = files.Upload(
            filename="diagnostic.txt",
            size=len(content),
            data_base64=base64.b64encode(content).decode(),
            sha256=hashlib.sha256(content).hexdigest(),
        )
        fid = files.upload_chunk(store, subject, pid, part)["id"]

        def download():
            return files.info(store, peer, pid, fid, 0)

        if not _denied(download, 404):
            return False
        files.change(store, subject, pid, fid, files.Grant(agent_id=peer.id))
        received = download()
        files.change(store, subject, pid, fid, files.Grant(agent_id=peer.id, allow=False))
        return (
            received["sha256"] == part.sha256
            and received["data_base64"] == part.data_base64
            and _denied(download, 404)
        )

    def memory() -> bool:
        lesson = vault.Lesson(title="Diagnostic lesson", observations="Isolated project evidence")
        own = vault.record(store, subject, pid, lesson)
        private = vault.record(store, author, other["id"], lesson)
        found = vault.lookup(store, subject, pid, query="diagnostic", category="LessonsLearned", limit=2)
        return [row["id"] for row in found["notes"]] == [own["id"]] and _denied(
            lambda: vault.lookup(store, subject, pid, note_id=private["id"]), 404
        )

    def permissions() -> bool:
        revision = "a" * 40
        assigned = "jayus-reviewer" if agent_id == "vihaan-orchestrator" else agent_id
        owner = "jayus-reviewer" if assigned == "bryce-backend" else "bryce-backend"
        implementer = humans[owner]
        task = service.add_task(
            implementer, pid, TaskCreate(title="Review fixture", owner=owner, commits=[revision])
        )
        request = reviews.ReviewRequest(
            task_id=task["id"], revision=revision, material="Setup diagnostic", reviewer=assigned
        )
        rid = reviews._request(store, implementer, pid, request)["id"]
        if reviews._detail(store, subject, pid, rid)["revision"] != revision:
            return False
        with store.read() as db:
            if not _denied(lambda: reviews.load_review(db, subject, pid, rid, deciding=True), 403):
                return False

            if not _denied(lambda: reviews.load_review(db, implementer, pid, rid, deciding=True), 403):
                return False

            def human_access():
                return reviews.load_review(db, humans[agent_id], pid, rid, deciding=True)

            if assigned != agent_id:
                return _denied(human_access, 403)
            return human_access()["reviewer"] == agent_id

    return {
        name: _probe(check)
        for name, check in zip(
            CHECK_NAMES, (tasks, messages, artifacts, memory, permissions), strict=True
        )
    }


def _isolated(agent_id: str) -> dict[str, bool]:
    try:
        with TemporaryDirectory(prefix="hub-setup-") as directory:
            return _fixtures(Path(directory), agent_id)
    except (HubError, OSError, sqlite3.Error, ValueError, KeyError):
        return dict.fromkeys(CHECK_NAMES, False)


async def run_checks(store: Store, actor: Actor, project: str, mcp: FastMCP) -> dict[str, bool]:
    """Verify membership, server-side discovery and disposable collaboration workflows.

    A successful result says nothing about a particular device, installed skill, provider
    login or native client's MCP transport. Each of those needs independent evidence.
    """
    agent_id = await anyio.to_thread.run_sync(_authorize, store, actor, project)
    required = REQUIRED_TOOLS.union(
        discovery_tools(agent_id), {"claim_next_task", "update_task", "saver_context"}
    )
    try:
        with anyio.fail_after(5):
            names = {tool.name for tool in await mcp.list_tools()}
    except (TimeoutError, RuntimeError, OSError, ValueError, HubError):
        names = set()
    results = await anyio.to_thread.run_sync(_isolated, agent_id)
    return {
        "identity": actor.agent_id == agent_id,
        "project": True,
        "tools": required <= names,
        **results,
    }
