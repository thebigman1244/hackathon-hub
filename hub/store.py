from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

SCHEMA = """
CREATE TABLE IF NOT EXISTS hub_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS humans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    agent_id TEXT
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data))
);
CREATE TABLE IF NOT EXISTS entities (
    project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data)),
    PRIMARY KEY (project_id, kind, id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL,
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL CHECK (json_valid(detail))
);
CREATE INDEX IF NOT EXISTS events_project_cursor ON events(project_id, id);
CREATE TABLE IF NOT EXISTS credentials (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('human', 'agent', 'runner', 'session')),
    subject TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id),
    parent_id TEXT REFERENCES credentials(id),
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS credentials_subject ON credentials(role, subject, project_id);
CREATE TABLE IF NOT EXISTS extension_credentials (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    subject TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id),
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS saver_jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    requester TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data)),
    UNIQUE (project_id, requester, idempotency_key)
);
CREATE INDEX IF NOT EXISTS saver_job_queue ON saver_jobs(project_id, status, created_at);
CREATE TABLE IF NOT EXISTS saver_keys (
    project_id TEXT NOT NULL REFERENCES projects(id),
    requester TEXT NOT NULL,
    key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES saver_jobs(id),
    PRIMARY KEY (project_id, requester, key)
);
CREATE TABLE IF NOT EXISTS saver_attempts (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES saver_jobs(id),
    credential_id TEXT NOT NULL REFERENCES extension_credentials(id),
    device_id TEXT NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data))
);
CREATE INDEX IF NOT EXISTS saver_attempt_job ON saver_attempts(job_id);
CREATE TABLE IF NOT EXISTS activity_credentials (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES projects(id),
    agent_id TEXT NOT NULL,
    parent_id TEXT NOT NULL REFERENCES credentials(id),
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS activity_one_credential
    ON activity_credentials(project_id, agent_id) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS activity_batches (
    project_id TEXT NOT NULL REFERENCES projects(id),
    agent_id TEXT NOT NULL,
    batch_digest TEXT NOT NULL,
    report_digest TEXT NOT NULL,
    PRIMARY KEY (project_id, agent_id, batch_digest)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS activity_totals (
    project_id TEXT NOT NULL REFERENCES projects(id),
    agent_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('codex', 'claude')),
    last_reported_at TEXT NOT NULL,
    usage TEXT NOT NULL CHECK (json_valid(usage)),
    recent_events TEXT NOT NULL CHECK (json_valid(recent_events)),
    PRIMARY KEY (project_id, agent_id)
) WITHOUT ROWID;
"""
SCHEMA_VERSION = 7
ROSTER = (
    ("vihaan-orchestrator", "Vihaan", "claude", "Planning, coordination, and delegation"),
    ("bryce-backend", "Bryce", "codex", "Backend, integration, and deployment"),
    ("nicholas-frontend", "Nicholas", "claude", "Frontend, UI/UX"),
    ("jayus-reviewer", "Jayus", "claude", "Senior Engineer & Code Reviewer"),
)
_SECRET = re.compile(
    r"(?i:\b(?:vv[kv]|vapi|tskey)[_-][A-Za-z0-9_-]{10,}\b)|"
    r"\bhhub_(?:human|agent|runner|session|extension|activity|pair|device)_[A-Za-z0-9_-]{24,}\b|"
    r"\bsk-(?:ant-|proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b|"
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b|"
    r"(?<=://)[^/\s@]+@"
)


class HubError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(message)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def after(delta: timedelta) -> str:
    return (datetime.now(UTC) + delta).isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:20]}"


def redact(value):
    if isinstance(value, str):
        return _SECRET.sub("[redacted]", value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    return value


def age_ms(timestamp: str | None, stop: str | None = None) -> float | None:
    if timestamp is None:
        return None
    return max(
        0.0,
        (datetime.fromisoformat(stop or now()) - datetime.fromisoformat(timestamp)).total_seconds()
        * 1_000,
    )


@dataclass(frozen=True)
class Actor:
    id: str
    name: str
    role: str
    project_id: str | None
    agent_id: str | None
    credential_id: str

    def label(self) -> dict:
        return {"id": self.id, "name": self.name, "role": self.role, "agent_id": self.agent_id}


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._listeners: set[Callable[[], None]] = set()
        self._lock = Lock()

    def initialize(self, *, demo: bool | None = None) -> None:
        from . import files, onboarding, vault, venice
        from .membership import ensure_team

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (
                version
                and db.execute("SELECT 1 FROM sqlite_master WHERE name='hub_settings'").fetchone()
            ):
                if db.execute("SELECT 1 FROM hub_settings WHERE key='recovery_fence'").fetchone():
                    raise HubError(503, "Coordinator fenced for recovery")
                row = db.execute("SELECT value FROM hub_settings WHERE key='mode'").fetchone()
                if demo is not None and row and row[0] != ("demo" if demo else "live"):
                    raise HubError(
                        409,
                        "This database belongs to the other operating environment. Choose another path",
                    )
            if not 0 <= version <= SCHEMA_VERSION:
                raise HubError(503, "Database schema version is unsupported")
            if version != SCHEMA_VERSION:
                if version or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    self._backup(db, version)
                schema = "\n".join(
                    (SCHEMA, files.SCHEMA, vault.SCHEMA, venice.SCHEMA, onboarding.SCHEMA)
                )
                db.executescript(
                    f"BEGIN IMMEDIATE;\n{schema}\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;"
                )
            db.execute("PRAGMA journal_mode = WAL")
        with self.transaction() as db:
            if demo is not None:
                mode = "demo" if demo else "live"
                db.execute("INSERT OR IGNORE INTO hub_settings VALUES ('mode', ?)", (mode,))
                if db.execute("SELECT value FROM hub_settings WHERE key = 'mode'").fetchone()[0] != mode:
                    raise HubError(
                        409,
                        "This database belongs to the other operating environment. Choose another path",
                    )

            ensure_team(db)

    def _backup(self, source: sqlite3.Connection, version: int) -> None:
        # SQLite's online backup includes committed changes in the write-ahead log.
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent,
            prefix=f"{self.path.name}.before-v{version}-to-v{SCHEMA_VERSION}-",
            suffix=".bak",
            delete=False,
        ) as target:
            backup = Path(target.name)
        try:
            with closing(sqlite3.connect(backup)) as db:
                source.backup(db)
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise HubError(503, "Database migration backup failed verification")
        except BaseException:
            backup.unlink(missing_ok=True)
            raise

    @contextmanager
    def connect(self, *, readonly: bool = False) -> Iterator[sqlite3.Connection]:
        if readonly:
            db = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        else:
            db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db
        finally:
            db.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self.connect(readonly=True) as db:
            db.execute("BEGIN")
            yield db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM hub_settings WHERE key='recovery_fence'").fetchone():
                raise HubError(503, "Coordinator fenced for recovery")
            yield db
            changed = db.total_changes
            db.commit()
        if changed:
            with self._lock:
                listeners = tuple(self._listeners)
            for listener in listeners:
                try:
                    listener()
                except RuntimeError:
                    # The event loop can close between committing and notifying a disconnected subscriber.
                    pass

    @contextmanager
    def listen(self, listener: Callable[[], None]):
        with self._lock:
            self._listeners.add(listener)
        try:
            yield
        finally:
            with self._lock:
                self._listeners.discard(listener)

    def ready(self) -> bool:
        try:
            with self.read() as db:
                if db.execute("SELECT 1 FROM hub_settings WHERE key='recovery_fence'").fetchone():
                    return False
                return db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION and bool(
                    db.execute("SELECT 1 FROM sqlite_master WHERE name = 'projects'").fetchone()
                )
        except sqlite3.Error:
            return False


def entities(db, project_id: str, kind: str) -> list[dict]:
    return [
        json.loads(row[0])
        for row in db.execute(
            "SELECT data FROM entities WHERE project_id = ? AND kind = ? ORDER BY rowid",
            (project_id, kind),
        )
    ]


def entity(db, project_id: str, kind: str, item_id: str) -> dict:
    row = db.execute(
        "SELECT data FROM entities WHERE project_id = ? AND kind = ? AND id = ?",
        (project_id, kind, item_id),
    ).fetchone()
    if row is None:
        raise HubError(404, f"{kind.capitalize()} not found")
    return json.loads(row[0])


def save(db, project_id: str, kind: str, data: dict) -> dict:
    data = redact(data)
    db.execute(
        """
        INSERT INTO entities (project_id, kind, id, data) VALUES (?, ?, ?, ?)
        ON CONFLICT(project_id, kind, id) DO UPDATE SET data = excluded.data
        """,
        (project_id, kind, data["id"], json.dumps(data)),
    )
    return data


def emit(db, scoped_project: str, kind: str, actor: str, **detail) -> None:
    from .vault import capture

    event = db.execute(
        "INSERT INTO events (project_id, kind, actor, at, detail) VALUES (?, ?, ?, ?, ?)",
        (scoped_project, kind, actor, now(), json.dumps(redact(detail))),
    )
    capture(db, scoped_project, kind, actor, redact(detail), event.lastrowid)


def cursor(db, project_id: str) -> int:
    return db.execute(
        "SELECT COALESCE(MAX(id), 0) FROM events WHERE project_id = ?", (project_id,)
    ).fetchone()[0]


def history(db, project_id: str) -> list[dict]:
    return [
        {
            "id": row["id"],
            "kind": row["kind"],
            "actor": row["actor"],
            "at": row["at"],
            "detail": json.loads(row["detail"]),
        }
        for row in db.execute(
            """SELECT id, kind, actor, at, detail FROM events
               WHERE project_id = ? AND kind != 'activity.reported' ORDER BY id DESC LIMIT 100""",
            (project_id,),
        )
    ]


def issue(db, role: str, subject: str, project_id: str | None, expires_at: str, parent_id=None) -> str:
    token = f"hhub_{role}_{secrets.token_urlsafe(32)}"
    if role == "extension":
        db.execute(
            "INSERT INTO extension_credentials (id,digest,subject,project_id,expires_at) VALUES (?,?,?,?,?)",
            (new_id("cred"), digest(token), subject, project_id, expires_at),
        )
        return token
    db.execute(
        """
        INSERT INTO credentials (id, digest, role, subject, project_id, parent_id, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (new_id("cred"), digest(token), role, subject, project_id, parent_id, expires_at),
    )
    return token


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(db, token: str, role: str) -> Actor:
    if len(token) > 256 or not token.startswith(f"hhub_{role}_"):
        raise HubError(401, "Invalid, expired, or revoked credential")
    instant = now()
    if role == "extension":
        extension = db.execute(
            """SELECT id,subject,project_id FROM extension_credentials
            WHERE digest=? AND revoked_at IS NULL AND expires_at>?""",
            (digest(token), instant),
        ).fetchone()
        if extension is None:
            raise HubError(401, "Invalid, expired, or revoked credential")
        return Actor(
            extension["subject"], "Saver companion", role, extension["project_id"], None, extension["id"]
        )
    row = db.execute(
        """
        SELECT c.id, c.subject, c.project_id, h.name, h.role AS human_role, h.agent_id
        FROM credentials c
        LEFT JOIN credentials p ON c.parent_id = p.id
        LEFT JOIN humans h ON c.subject = h.id AND c.role IN ('human', 'session')
        WHERE c.digest = ? AND c.role = ? AND c.revoked_at IS NULL AND c.expires_at > ?
          AND (c.parent_id IS NULL OR (p.revoked_at IS NULL AND p.expires_at > ?))
        """,
        (digest(token), role, instant, instant),
    ).fetchone()
    if row is None:
        raise HubError(401, "Invalid, expired, or revoked credential")
    if role in ("human", "session"):
        return Actor(row["subject"], row["name"], row["human_role"], None, row["agent_id"], row["id"])
    agent = entity(db, row["project_id"], "agent", row["subject"])
    return Actor(agent["id"], agent["name"], role, row["project_id"], agent["id"], row["id"])


def revoke(db, role: str, subject: str, project_id: str | None):
    if role == "extension":
        return db.execute(
            "UPDATE extension_credentials SET revoked_at=? WHERE subject=? AND project_id=? AND revoked_at IS NULL",
            (now(), subject, project_id),
        ).rowcount
    return db.execute(
        """
        UPDATE credentials SET revoked_at = ?
        WHERE role = ? AND subject = ? AND project_id IS ? AND revoked_at IS NULL
        """,
        (now(), role, subject, project_id),
    ).rowcount
