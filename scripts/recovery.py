"""Operator-only recovery tools. Never automatically promote on an unreachable health check."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import stat
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

VAULT = "HackathonMemory"
DATABASE = "hub.sqlite3"
FENCE = "recovery_fence"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def probe(origin: str) -> int:
    parsed = urlsplit(origin)
    local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or not (parsed.scheme == "https" or (local and parsed.scheme == "http"))
    ):
        raise ValueError("Supply only an HTTPS origin or loopback HTTP origin")
    try:
        with httpx.stream(
            "GET", f"{origin.rstrip('/')}/api/health", timeout=5, trust_env=False
        ) as response:
            if response.status_code == 200:
                payload = json.loads(next(response.iter_bytes(chunk_size=4096), b""))
                if (
                    isinstance(payload, dict)
                    and payload.get("server") == payload.get("database") == "ready"
                    and payload.get("demo") is False
                ):
                    print(f"{now()} Primary reports ready")
                    return 0
    except (ValueError, httpx.HTTPError):
        pass
    print(
        f"{now()} Primary unavailable or unexpected health response. Confirm isolation before promotion.",
        file=sys.stderr,
    )
    return 1


def database(path: Path, mode: str):
    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected an existing regular database file")
    return closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=10))


def validate(db: sqlite3.Connection):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite foreign key check failed")
    if db.execute("SELECT value FROM hub_settings WHERE key='mode'").fetchone() != ("live",):
        raise ValueError("Expected a live Hub database")
    if not db.execute("SELECT 1 FROM projects LIMIT 1").fetchone():
        raise ValueError("Expected at least one project")

    # The SQLite structure alone does not prove the shared payload matches its metadata.
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if not tables.intersection({"project_files", "file_content"}):
        return  # Earlier schemas have no shared artifacts.
    for row_id, size, received, version, expected, length in db.execute(
        """SELECT c.rowid, f.size, f.received, f.version, f.sha256, length(c.content)
           FROM project_files f LEFT JOIN file_content c ON c.file_id=f.id"""
    ):
        if row_id is None or length != size:
            raise ValueError("Missing or truncated shared file content")
        if version is None:
            continue  # Incomplete uploads have no final digest yet.
        actual = hashlib.sha256()
        if size:
            with db.blobopen("file_content", "content", row_id, readonly=True) as payload:
                while block := payload.read(65536):
                    actual.update(block)
        if received != size or expected != actual.hexdigest():
            raise ValueError("Shared file digest mismatch")


def set_fence(db: sqlite3.Connection, kind: str) -> str:
    identity = f"{kind}-{secrets.token_hex(10)}"
    db.execute("INSERT OR REPLACE INTO hub_settings VALUES (?,?)", (FENCE, identity))
    return identity


def fence(path: Path):
    with database(path, "rw") as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM hub_settings WHERE key=?", (FENCE,)).fetchone()
        identity = row[0] if row else set_fence(db, "primary")
    print(f"Fence {identity}. Stop the service and isolate external routes.")


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_file(source: Path, target: Path) -> str:
    digest = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("Links and non-regular files cannot be backed up")
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        before = os.fstat(src.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("Unsupported file or hard link")
        with target.open("xb") as dest:
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                dest.write(chunk)
            dest.flush()
            os.fsync(dest.fileno())
        after = os.fstat(src.fileno())
        if (
            before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != after.st_size
            or not os.path.samestat(after, source.lstat())
        ):
            raise ValueError("File changed during copy. Pause edits and retry in a fresh directory.")
    return digest.hexdigest()


def vault_files(folder: Path):
    if folder.is_symlink():
        raise ValueError("Vault symlink refused")
    if not folder.exists():
        return
    for item in sorted(folder.iterdir()):
        if item.is_symlink():
            raise ValueError("Vault symlink refused")
        if item.is_dir():
            if item.name != ".obsidian":
                yield from vault_files(item)
        elif item.suffix.lower() == ".md":
            yield item


def fresh(target: Path, restricted: Path):
    if target.resolve().is_relative_to(restricted.resolve()):
        raise ValueError("Choose a destination outside the source tree")
    target.mkdir(mode=0o700, parents=True, exist_ok=False)


def backup(path: Path, target: Path):
    fresh(target, path.parent)
    snapshot = target / DATABASE
    with database(path, "ro") as source, closing(sqlite3.connect(snapshot)) as dest:
        source.execute("BEGIN")
        source.execute("SELECT COUNT(*) FROM projects").fetchone()
        taken = now()
        source.backup(dest)
        source.rollback()
        dest.execute("PRAGMA journal_mode=DELETE")
        with dest:
            set_fence(dest, "snapshot")
        validate(dest)
        schema = dest.execute("PRAGMA user_version").fetchone()[0]
    hashes = {DATABASE: checksum(snapshot)}
    for item in vault_files(path.parent / VAULT):
        name = item.relative_to(path.parent).as_posix()
        hashes[name] = copy_file(item, target / name)
    manifest = target / "manifest.json"
    with manifest.open("x") as out:
        json.dump({"format": 1, "taken": taken, "schema": schema, "sha256": hashes}, out, sort_keys=True)
        out.flush()
        os.fsync(out.fileno())
    print(f"Snapshot {taken}. Save manifest SHA-256 separately: {checksum(manifest)}")


def read_manifest(source: Path, expected: str):
    manifest = source / "manifest.json"
    if source.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        raise ValueError("Select a regular backup directory")
    raw = manifest.read_bytes()
    if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), expected):
        raise ValueError("Manifest hash mismatch")
    record = json.loads(raw)
    if record["format"] != 1:
        raise ValueError("Unknown backup format")
    return record


def verify(source: Path, expected: str):
    record = read_manifest(source, expected)
    snapshot = source / DATABASE
    if snapshot.is_symlink() or not snapshot.is_file():
        raise ValueError("Select a regular backup file")
    hashes = {DATABASE: checksum(snapshot)}
    for item in vault_files(source / VAULT):
        if not item.is_file():
            raise ValueError("Invalid note in backup")
        hashes[item.relative_to(source).as_posix()] = checksum(item)
    if hashes != record["sha256"]:
        raise ValueError("Backup incomplete or modified")
    # A completed snapshot is standalone. Never consult stray journal/WAL sidecars.
    with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        validate(db)
        if not db.execute(
            "SELECT 1 FROM hub_settings WHERE key=? AND value LIKE 'snapshot-%'", (FENCE,)
        ).fetchone():
            raise ValueError("Expected a fenced backup")
    print(
        f"Verified snapshot {record['taken']} including stored file digests and {len(hashes) - 1} notes"
    )


def restore(source: Path, expected: str, target: Path):
    record = read_manifest(source, expected)
    fresh(target, source)
    # Derive paths from a constrained filesystem walk, never filenames supplied by a manifest.
    hashes = {DATABASE: copy_file(source / DATABASE, target / DATABASE)}
    for item in vault_files(source / VAULT):
        name = item.relative_to(source).as_posix()
        # Preserve possibly edited exports apart from the operational vault. Regenerate
        # authoritative Markdown from the consistent SQLite snapshot on next startup.
        dest = target if name.startswith(VAULT + "/HumanNotes/") else target / "PreviousExports"
        hashes[name] = copy_file(item, dest / name)
    if hashes != record["sha256"]:
        raise ValueError("Backup incomplete or modified. Do not activate this copy.")
    with database(target / DATABASE, "rw") as db, db:
        validate(db)
        if not db.execute(
            "SELECT 1 FROM hub_settings WHERE key=? AND value LIKE 'snapshot-%'", (FENCE,)
        ).fetchone():
            raise ValueError("Snapshot fence missing")
        identity = set_fence(db, "restore")
    print(f"Restored snapshot from {record['taken']}. Offline fence {identity}")


def activate(path: Path, identity: str):
    if not identity.startswith(("primary-", "restore-")):
        raise ValueError("Use the fence ID from fence or restore. Never activate a backup in place.")
    with database(path, "rw") as db, db:
        db.execute("BEGIN IMMEDIATE")
        validate(db)
        if (
            db.execute("DELETE FROM hub_settings WHERE key=? AND value=?", (FENCE, identity)).rowcount
            != 1
        ):
            raise ValueError("Fence ID does not match this database")
        stamp = now()
        # The snapshot may predate an actual dispatch. No automatic replay of provider calls or native runs.
        db.execute("UPDATE projects SET data=json_set(data, '$.paused', json('true'))")
        db.execute("""UPDATE entities SET data=json_set(data, '$.device_connected', json('false'), '$.last_seen', NULL)
                      WHERE kind='agent'""")
        # Preserve usage and event history, invalidate presence from the previous authority.
        db.execute("DELETE FROM entities WHERE kind IN ('inbox_check','mcp_contact')")
        db.execute("UPDATE entities SET data=json_set(data,'$.last_at',NULL) WHERE kind='mcp_usage'")
        db.execute("INSERT OR REPLACE INTO hub_settings VALUES ('activated_at',?)", (stamp,))
        db.execute("""UPDATE entities SET data=json_set(data, '$.state','uncertain',
                      '$.error','Check native session and branch after recovery')
                      WHERE kind='run' AND json_extract(data,'$.state')='active'""")
        db.execute(
            "UPDATE entities SET data=json_set(data,'$.enabled',json('false')) WHERE kind='saver_config'"
        )
        db.execute("DELETE FROM entities WHERE kind='saver_companion'")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='setup_devices'").fetchone():
            db.execute(
                """UPDATE credentials SET revoked_at=? WHERE revoked_at IS NULL
                          AND id IN (SELECT agent_credential FROM setup_devices)""",
                (stamp,),
            )
            db.execute(
                """UPDATE setup_devices SET revoked_at=?, pair_hash=NULL, device_hash=NULL,
                          agent_credential=NULL WHERE revoked_at IS NULL""",
                (stamp,),
            )
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='venice_accounts'").fetchone():
            db.execute("""UPDATE venice_accounts SET settings=json_set(settings,
                          '$.enabled',json('false'),'$.daily_usd',0,'$.daily_requests',0),
                          checked_at=NULL,last_error=NULL""")
        if (
            identity.startswith("restore-")
            and db.execute("SELECT 1 FROM sqlite_schema WHERE name='vault_notes'").fetchone()
        ):
            db.execute("UPDATE vault_notes SET export_state='pending'")
        db.execute("""UPDATE saver_jobs SET data=json_set(data, '$.status','uncertain'),status='uncertain'
                      WHERE status IN ('queued','companion_received','provider_requested')""")
        db.execute(
            "UPDATE credentials SET revoked_at=? WHERE role='session' AND revoked_at IS NULL", (stamp,)
        )
        db.execute(
            """INSERT INTO events(project_id,kind,actor,at,detail)
                      SELECT id,'recovery.activated','operator',?,? FROM projects""",
            (stamp, json.dumps({"paused": True})),
        )
    print(
        "Activated offline database. Dispatch paused, Saver and Venice disabled, previous dashboard sessions revoked."
    )


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe").add_argument("origin")
    for action in ("fence", "backup", "activate"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--db", type=Path, required=True)
        if action == "backup":
            cmd.add_argument("--out", type=Path, required=True)
            cmd.add_argument(
                "--require-separate-volume",
                action="store_true",
                help="Require an existing destination parent on another filesystem",
            )
        if action == "activate":
            cmd.add_argument("--fence-id", required=True)
            cmd.add_argument("--confirm-other-primaries-isolated", required=True, action="store_true")
    for action in ("verify", "restore"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--source", type=Path, required=True)
        cmd.add_argument("--sha256", required=True)
        if action == "restore":
            cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "probe":
        return probe(args.origin)
    if args.command == "fence":
        fence(args.db)
    elif args.command == "backup":
        if args.require_separate_volume:
            parent = args.out.parent
            if (
                not parent.is_dir()
                or parent.is_symlink()
                or parent.stat().st_dev == args.db.stat().st_dev
            ):
                raise ValueError("Select an existing backup directory on a separate mounted volume")
        backup(args.db, args.out)
    elif args.command == "verify":
        verify(args.source, args.sha256)
    elif args.command == "restore":
        restore(args.source, args.sha256, args.out)
    else:
        activate(args.db, args.fence_id)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
        raise SystemExit(f"Recovery stopped: {exc}. Quarantine any partial output.") from None
