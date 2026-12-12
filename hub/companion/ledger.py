"""Local delivery outbox, scoped cache and transactional Jev budget."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Iterator

from .provider import DEFAULT_PRICE, PINNED_MODELS, ProviderName

NANODOLLARS = 1_000_000_000
CACHE_LIFETIME_SECONDS = 24 * 60 * 60
CACHE_POLICY = "jev-decision-text-v1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts (
    hub TEXT NOT NULL, project TEXT NOT NULL, event_id INTEGER NOT NULL, kind TEXT NOT NULL,
    job_id TEXT, PRIMARY KEY (hub, project, event_id)
);
CREATE TABLE IF NOT EXISTS jobs (
    hub TEXT NOT NULL, project TEXT NOT NULL, task_id TEXT, job_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL, phase TEXT NOT NULL, updated_at TEXT NOT NULL,
    result TEXT, PRIMARY KEY (hub, project, job_id, attempt_id)
);
CREATE TABLE IF NOT EXISTS budget (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hub TEXT NOT NULL, project TEXT NOT NULL,
    task_id TEXT, job_id TEXT NOT NULL, attempt_id TEXT NOT NULL, provider TEXT NOT NULL,
    day TEXT NOT NULL, phase TEXT NOT NULL, reserved INTEGER NOT NULL,
    input_tokens INTEGER, output_tokens INTEGER, estimated INTEGER, reported INTEGER, reserved_at TEXT
);
CREATE INDEX IF NOT EXISTS budget_scope ON budget(day, hub, project, task_id);
CREATE TABLE IF NOT EXISTS budget_corrections (
    budget_id INTEGER PRIMARY KEY REFERENCES budget(id),
    charge INTEGER NOT NULL, basis TEXT NOT NULL, recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cached_answers (
    key TEXT PRIMARY KEY, updated_at INTEGER NOT NULL, data TEXT NOT NULL
);
"""


def utc_stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def nanos(amount: float | Decimal) -> int:
    return int((Decimal(str(amount)) * NANODOLLARS).to_integral_value(rounding=ROUND_CEILING))


def reservation_for(body: bytes, price: float) -> int:
    # Reserve one token per serialized UTF-8 byte plus protocol headroom.
    # Actual provider figures settle this estimate when available.
    return nanos(Decimal(len(body) + 1024) * Decimal(str(max(price, DEFAULT_PRICE))) / 1_000_000)


def cache_key(hub: str, job: dict, provider: ProviderName, sanitized_payload: bytes) -> str:
    # Include ordered options and rubric levels as serialized on the wire.
    metadata = json.dumps(
        [
            CACHE_POLICY,
            hub,
            job["project_id"],
            provider,
            PINNED_MODELS[provider],
            job["operation"],
            job["evidence_hash"],
            job["cache_key"],
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(metadata.encode() + b"\0" + sanitized_payload).hexdigest()


class Ledger:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.connect(write=True) as db:
            if not any(row["name"] == "reserved_at" for row in db.execute("PRAGMA table_info(budget)")):
                db.execute("ALTER TABLE budget ADD COLUMN reserved_at TEXT")

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    def set(self, key: str, value) -> None:
        with self.connect(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES (?, ?)",
                (key, json.dumps(value)),
            )

    def get(self, key: str, default=None):
        with self.connect() as db:
            row = db.execute("SELECT data FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def events(self, hub: str, project: str, events: list[dict], cursor: int) -> None:
        with self.connect(write=True) as db:
            db.executemany(
                "INSERT OR IGNORE INTO receipts VALUES (?, ?, ?, ?, ?)",
                [(hub, project, item["id"], item["kind"], item.get("job_id")) for item in events],
            )
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES (?, ?)",
                (f"cursor:{hub}:{project}", json.dumps(cursor)),
            )
            db.execute(
                "DELETE FROM receipts WHERE hub=? AND project=? AND event_id < ?",
                (hub, project, cursor - 1000),
            )

    def received(self, hub: str, job: dict) -> bool:
        with self.connect(write=True) as db:
            row = db.execute(
                """INSERT OR IGNORE INTO jobs
                (hub, project, task_id, job_id, attempt_id, phase, updated_at)
                VALUES (?, ?, ?, ?, ?, 'received', ?)""",
                (hub, job["project_id"], job.get("task_id"), job["id"], job["attempt_id"], utc_stamp()),
            )
            return row.rowcount == 1

    def phase(self, hub: str, job: dict, phase: str, result: dict | None = None) -> None:
        with self.connect(write=True) as db:
            db.execute(
                """UPDATE jobs SET phase=?, updated_at=?, result=coalesce(?, result)
                WHERE hub=? AND project=? AND job_id=? AND attempt_id=?""",
                (
                    phase,
                    utc_stamp(),
                    None if result is None else json.dumps(result, allow_nan=False),
                    hub,
                    job["project_id"],
                    job["id"],
                    job["attempt_id"],
                ),
            )

    def cached(self, key: str) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT data FROM cached_answers WHERE key=? AND updated_at >= ?",
                (key, int(datetime.now(UTC).timestamp()) - CACHE_LIFETIME_SECONDS),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def cache(self, key: str, result: dict) -> None:
        value = {name: result[name] for name in ("status", "model", "answers")}
        with self.connect(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO cached_answers VALUES (?, ?, ?)",
                (key, int(datetime.now(UTC).timestamp()), json.dumps(value, allow_nan=False)),
            )
            db.execute(
                "DELETE FROM cached_answers WHERE key IN "
                "(SELECT key FROM cached_answers ORDER BY updated_at DESC LIMIT -1 OFFSET 512)"
            )

    def reserve(
        self,
        hub: str,
        job: dict,
        provider: ProviderName,
        amount: int,
        limits: dict,
    ) -> tuple[int | None, str]:
        day = utc_stamp()[:10]
        with self.connect(write=True) as db:
            daily = db.execute(
                """SELECT count(*) FILTER (WHERE day=? AND phase!='void') AS calls,
                coalesce(sum(
                    CASE WHEN phase IN ('held', 'sent', 'uncertain') THEN reserved
                         WHEN phase='settled' AND day=? THEN max(coalesce(estimated,0),coalesce(reported,0))
                         WHEN phase='reconciled' AND day=? THEN corrections.charge
                         ELSE 0 END), 0) AS spent FROM budget
                         LEFT JOIN budget_corrections AS corrections ON corrections.budget_id = budget.id""",
                (day, day, day),
            ).fetchone()
            if daily["calls"] >= limits["daily_calls"]:
                return None, "Companion-wide daily request limit reached."
            if daily["spent"] + amount > nanos(limits["daily_budget_usd"]):
                return None, "Companion-wide daily spending limit reached."
            project = db.execute(
                """SELECT coalesce(sum(
                    CASE WHEN phase IN ('held','sent','uncertain') THEN reserved
                         WHEN phase='settled' THEN max(coalesce(estimated,0),coalesce(reported,0))
                         WHEN phase='reconciled' THEN corrections.charge
                         ELSE 0 END), 0) AS spent FROM budget
                         LEFT JOIN budget_corrections AS corrections ON corrections.budget_id = budget.id
                         WHERE hub=? AND project=?""",
                (hub, job["project_id"]),
            ).fetchone()
            if project["spent"] + amount > nanos(limits["project_budget_usd"]):
                return None, "Persistent project spending limit reached."
            if job.get("task_id"):
                count = db.execute(
                    """SELECT count(*) FROM budget WHERE hub=? AND project=? AND task_id=?
                    AND phase!='void'""",
                    (hub, job["project_id"], job["task_id"]),
                ).fetchone()[0]
                if count >= limits["per_task_calls"]:
                    return None, "Request limit reached for this task."
            else:
                # Unscoped requests share a daily allowance, even if a client omits task_id.
                count = db.execute(
                    """SELECT count(*) FROM budget WHERE hub=? AND project=? AND task_id IS NULL
                    AND day=? AND phase!='void'""",
                    (hub, job["project_id"], day),
                ).fetchone()[0]
                if count >= limits["per_task_calls"]:
                    return None, "Daily limit reached for requests without a task."
            row = db.execute(
                """INSERT INTO budget
                (hub,project,task_id,job_id,attempt_id,provider,day,phase,reserved,reserved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'held', ?, ?)""",
                (
                    hub,
                    job["project_id"],
                    job.get("task_id"),
                    job["id"],
                    job["attempt_id"],
                    provider,
                    day,
                    amount,
                    utc_stamp(),
                ),
            )
            return int(row.lastrowid), ""

    def record(self, reservation: int, phase: str, usage: dict | None = None) -> None:
        usage = usage or {}
        with self.connect(write=True) as db:
            db.execute(
                """UPDATE budget SET phase=?, input_tokens=?, output_tokens=?, estimated=?, reported=?
                WHERE id=?""",
                (
                    phase,
                    usage.get("input_tokens"),
                    usage.get("output_tokens"),
                    None if "estimated_usd" not in usage else nanos(usage["estimated_usd"]),
                    None
                    if "provider_reported_usd" not in usage
                    else nanos(usage["provider_reported_usd"]),
                    reservation,
                ),
            )

    def finish(
        self,
        hub: str,
        job: dict,
        result: dict,
        reservation: int,
        budget_phase: str,
    ) -> None:
        """Commit the usage settlement and result outbox in the same SQLite transaction."""
        usage = result.get("usage", {})
        with self.connect(write=True) as db:
            db.execute(
                """UPDATE budget SET phase=?, input_tokens=?, output_tokens=?, estimated=?, reported=?
                WHERE id=?""",
                (
                    budget_phase,
                    usage.get("input_tokens"),
                    usage.get("output_tokens"),
                    None if "estimated_usd" not in usage else nanos(usage["estimated_usd"]),
                    None
                    if "provider_reported_usd" not in usage
                    else nanos(usage["provider_reported_usd"]),
                    reservation,
                ),
            )
            db.execute(
                """UPDATE jobs SET phase='result_stored', updated_at=?, result=?
                WHERE hub=? AND project=? AND job_id=? AND attempt_id=?""",
                (
                    utc_stamp(),
                    json.dumps(result, allow_nan=False),
                    hub,
                    job["project_id"],
                    job["id"],
                    job["attempt_id"],
                ),
            )

    def recover(self) -> None:
        """Reconcile interruption without repeating a provider request."""
        with self.connect(write=True) as db:
            interrupted = db.execute(
                """SELECT jobs.rowid, jobs.phase, budget.provider,
                   EXISTS(SELECT 1 FROM budget AS sent WHERE sent.hub=jobs.hub
                   AND sent.project=jobs.project AND sent.job_id=jobs.job_id
                   AND sent.attempt_id=jobs.attempt_id AND sent.phase='sent') AS was_sent
                   FROM jobs LEFT JOIN budget ON budget.id=(
                     SELECT max(id) FROM budget AS latest WHERE latest.hub=jobs.hub
                     AND latest.project=jobs.project AND latest.job_id=jobs.job_id
                     AND latest.attempt_id=jobs.attempt_id)
                   WHERE jobs.phase IN ('received','provider_requested')"""
            ).fetchall()
            for row in interrupted:
                uncertain = bool(row["was_sent"])
                result = {
                    "status": "unavailable",
                    "reason": (
                        "The companion stopped after starting the request. Provider billing is uncertain."
                        if uncertain
                        else "The companion stopped before sending this request."
                    ),
                    "error_code": "restart_uncertain" if uncertain else "restart_before_request",
                    "uncertain": uncertain,
                    "provider_request": uncertain,
                }
                if row["provider"]:
                    result["provider"] = row["provider"]
                db.execute(
                    "UPDATE jobs SET phase='result_stored', updated_at=?, result=? WHERE rowid=?",
                    (utc_stamp(), json.dumps(result), row["rowid"]),
                )
            db.execute("UPDATE budget SET phase='uncertain' WHERE phase='sent'")
            db.execute("UPDATE budget SET phase='void' WHERE phase='held'")

    def pending(self, hub: str, project: str) -> list[tuple[dict, dict]]:
        with self.connect() as db:
            rows = db.execute(
                """SELECT project, job_id, attempt_id, result FROM jobs
                WHERE hub=? AND project=? AND phase='result_stored' ORDER BY updated_at LIMIT 20""",
                (hub, project),
            ).fetchall()
        return [
            (
                {"project_id": row["project"], "id": row["job_id"], "attempt_id": row["attempt_id"]},
                json.loads(row["result"]),
            )
            for row in rows
        ]

    def jobs(self, hub: str, project: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                """SELECT job_id,attempt_id,task_id,phase,updated_at,result FROM jobs
                WHERE hub=? AND project=? ORDER BY updated_at DESC, rowid DESC LIMIT 12""",
                (hub, project),
            ).fetchall()
        return [
            {
                "job_id": row["job_id"],
                "attempt_id": row["attempt_id"],
                "task_id": row["task_id"],
                "status": row["phase"],
                "updated_at": row["updated_at"],
                "retry_count": result.get("retry_count", 0),
                "detail": result.get("reason") or result.get("status") or "",
                "result": {
                    field: result[field]
                    for field in ("status", "model", "provider", "reason", "answers")
                    if field in result
                }
                or None,
            }
            for row in rows
            if (result := json.loads(row["result"] or "{}")) is not None
        ]

    def remove_old_records(self) -> None:
        with self.connect(write=True) as db:
            db.execute(
                """DELETE FROM jobs WHERE phase IN ('result_delivered','superseded')
                AND updated_at < datetime('now','-14 days','utc')"""
            )

    def uncertain_reservations(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                """SELECT id, project, job_id, attempt_id, provider, coalesce(reserved_at, day) AS at, reserved
                FROM budget WHERE phase='uncertain' ORDER BY id DESC LIMIT 100"""
            ).fetchall()
        return [
            {
                **{name: row[name] for name in row.keys() if name != "reserved"},
                "reserved_usd": row["reserved"] / NANODOLLARS,
            }
            for row in rows
        ]

    def reconcile(self, reservation: int, amount: Decimal, basis: str) -> None:
        if not amount.is_finite() or not 0 <= amount <= 1000:
            raise ValueError("Use a confirmed amount from $0 through $1,000.")
        if basis not in ("provider_activity", "provider_invoice"):
            raise ValueError("Use a provider activity record or invoice as the basis.")
        with self.connect(write=True) as db:
            row = db.execute(
                "UPDATE budget SET phase='reconciled' WHERE id=? AND phase='uncertain'", (reservation,)
            )
            if row.rowcount != 1:
                raise ValueError("No unresolved reservation matched that ID.")
            db.execute(
                "INSERT INTO budget_corrections VALUES (?, ?, ?, ?)",
                (reservation, nanos(amount), basis, utc_stamp()),
            )

    def usage(self) -> dict:
        with self.connect() as db:
            totals = db.execute(
                """SELECT count(*) FILTER (WHERE day=? AND phase!='void') AS calls,
                   sum(input_tokens) AS input_tokens,sum(output_tokens) AS output_tokens,
                   sum(estimated) AS estimated,sum(reported) AS reported,
                   sum(reserved) FILTER (WHERE phase IN ('held','sent','uncertain')) AS reserved,
                   sum(corrections.charge) AS reconciled
                   FROM budget LEFT JOIN budget_corrections AS corrections ON corrections.budget_id=budget.id""",
                (utc_stamp()[:10],),
            ).fetchone()
        return {
            "reserved_calls": totals["calls"],
            "reported_input_tokens": totals["input_tokens"],
            "reported_output_tokens": totals["output_tokens"],
            "estimated_usd": None if totals["estimated"] is None else totals["estimated"] / NANODOLLARS,
            "provider_reported_usd": None
            if totals["reported"] is None
            else totals["reported"] / NANODOLLARS,
            "reserved_usd": (totals["reserved"] or 0) / NANODOLLARS,
            "operator_reconciled_usd": (
                None if totals["reconciled"] is None else totals["reconciled"] / NANODOLLARS
            ),
        }
