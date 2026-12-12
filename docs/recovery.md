# MacBook recovery and deliberate handoff

The [MacBook deployment](deployment.md) has one writable coordinator. These procedures are pending a recovery drill. A timeout may mean network partition. Do not activate another copy until the former writer has been positively isolated.

## Diagnose first

| Symptom | Action |
|---|---|
| Sleep, lid closure or shutdown | Restore power and wake the Mac. Check login, local health, disk space and the authorized network. Start the Hub only after confirming ownership. Check the companion and each needed route separately. |
| Coordinator failed | Check the local probe and private service log. Use the [LaunchAgent controls](deployment.md#operate-the-mac) to stop retries, correct configuration or storage and restart. Never bootstrap an empty database over a missing volume. |
| Companion or hosted provider failed | Pause affected jobs. Keep ordinary tasks, messages, files and memory available. Check project credentials, usage and uncertain requests before restarting the companion or approving further inference. Never fall back to another account automatically. |
| Tunnel failure | Check loopback readiness first. Repair the connector or switch to a preconfigured ZeroTier or LAN HTTPS route to the same service. |
| Venue internet loss | Use local DNS and trusted LAN HTTPS on the Mango network. Tasks, messages, files and available vault data can continue while the Mac and local network work. Cloud inference and hosted Git access require internet. |
| Mac hardware or disk loss | Changing routes cannot recover the host. Restore the latest verified snapshot on repaired hardware or an authorized replacement after isolating the previous writer. Expect loss of any later unbacked-up changes. |

## Capture a backup

Use a private operator shell on the authoritative host, from the checkout. Use the installed Hub Python environment. The following examples assume `python` resolves to that interpreter. Use directories outside the checkout, vault and public web root. On the mounted encrypted disk create an owner-only Hub folder first. The separate-volume check rejects a missing parent or the database filesystem. The operator must independently confirm physical separation and encryption. Restrict access with owner-only permissions and encrypted storage. Work only on trusted local filesystems where untrusted processes cannot change paths during the copy.

```sh
umask 077
DB=/absolute/private/live/hub.sqlite3
SNAPSHOT="/Volumes/EncryptedTeamBackup/Hub/hub-$(date -u +%Y%m%dT%H%M%SZ)"
python scripts/recovery.py backup --db "$DB" --out "$SNAPSHOT" --require-separate-volume
```

Before writing, confirm the encrypted volume is mounted at the selected path and is physically separate from the Mac. Never create a local directory as a substitute for a missing mount. Alternatively transfer a private staging snapshot to protected off-device storage over an authenticated encrypted channel. Snapshots contain sensitive plaintext team data. The script sets private permissions and **does not encrypt or transfer** the directory. Keep at least two verified generations and the matching source release. Save the printed manifest SHA-256 in a separate trusted record with the UTC timestamp and release identifier. A digest supplied by the same untrusted source cannot authenticate a backup.

After copying, select the off-device snapshot and check it against the independently recorded manifest digest. Keep the disk physically separate after safe ejection.

```sh
python scripts/recovery.py verify --source "$SNAPSHOT" --sha256 "$TRUSTED_MANIFEST_DIGEST"
```

Verification checks the manifest, every Markdown digest, database bytes, SQLite integrity, foreign keys, the snapshot fence, shared file lengths and each completed artifact’s SHA-256. It reads a standalone copy without activating it. Incomplete uploads have no final digest. Snapshot and restore also run content checks. Each timestamped backup keeps its own vault generation. Rebuild disposable Graphify indexes from trusted source revisions.

The online SQLite snapshot includes committed WAL changes, shared file bytes and permissions, jobs, review records, provider ciphertext and authoritative vault records. The copy is fenced and checked for SQLite integrity and foreign keys. The script copies Markdown from the dedicated sibling vault, including HumanNotes. Close note editors first. Filesystem edits are separate from the SQL transaction. Links are refused. Obsidian configuration, plugins and non-Markdown attachments are excluded. Store shared binary artifacts in Files. Back up Git worktrees, unpushed changes, local runner checkpoints and secrets separately. Keep `HUB_VENICE_MASTER_KEY` in a separate recovery secret store. Do not bundle provider tokens or native credentials.

Back up before each release, at milestones and before a planned cutover. Keep the newest known-good off-device copy even when taking a new one. If a copy fails or lacks a manifest, quarantine it and retry to a new path. The recovery script expects an initialized live Hub database, never a demo.

## Deliberate handoff

1. From an independent machine run `python scripts/recovery.py probe https://hub.example.org` with the actual origin. Exit 0 means the server and database report ready in live mode. A nonzero result requires investigation. Check connectivity, TLS, server health and storage before considering failover. The probe never modifies state.
2. Stop native loops, runners and companion requests. For a planned switch, pause dispatch for each project and wait for work to settle. In the primary shell run `python scripts/recovery.py fence --db "$DB"`. Record its ID privately. The V2 store serializes the fence with writes, refuses subsequent transactions and reports unavailable on health checks. Older releases cannot enforce the fence. Stop the service, disable automatic restart and isolate routes and clients. A fence does not interrupt an already-issued external request. Take a final backup if possible. If the host is unreachable, independently confirm it is powered down or fully isolated before promotion.
3. Select the newest trustworthy snapshot and matching release. Transfer it and obtain its independently stored digest. Restore to a **new**, private local directory with no existing files or SQLite sidecars. Never overwrite the previous installation.

```sh
RESTORED=/private/hub/restore-01
python scripts/recovery.py restore --source "$SNAPSHOT" --sha256 "$TRUSTED_MANIFEST_DIGEST" --out "$RESTORED"
```

4. Confirm the source time, project history, trusted host and other-primary isolation. Record the restore fence ID printed by the command. Leave the original backup untouched. Only after isolation, while the selected Hub is stopped, run the following.

```sh
python scripts/recovery.py activate --db "$RESTORED/hub.sqlite3" \
  --fence-id "$RESTORE_FENCE_ID" --confirm-other-primaries-isolated
```

5. Activation pauses project dispatch, marks active native runs and outstanding Saver jobs uncertain, clears runner connections and invalidates old MCP, inbox and native presence signals while retaining measured usage, disables Saver and Venice, zeros Venice limits, and revokes active browser sessions, helper pairings and their device-issued MCP credentials. Re-register devices after recovery. Original standalone credentials remain subject to expiry and reconciliation. HumanNotes return to the vault. Prior generated Markdown is preserved under `PreviousExports` for comparison and the export worker regenerates authoritative Markdown from SQLite. Review any conflicts. Before restoring network access, rotate credentials revoked or exposed since the snapshot. If uncertain, rotate all affected human, agent, runner and extension credentials and revoke associated activity reporters. Never assume later revocations survived.
6. Start the selected host privately. Verify recovery against the recorded timestamp, projects, event history, file hashes and vault source references. Update each authorized route and check readiness from a client. If the hostname changed, update `HACKATHON_PUBLIC_URL`, proxy configuration, dashboard URL, MCP URLs, runner and companion origins together. Reauthenticate clients individually. Hold native loops until reconciliation.
7. Compare checkpoints with each checkout's branch, commit, dirty files, task, delivery receipts and any newer external side effects. Resolve uncertain runs only after inspecting actual work. Check provider history, charges and reservations before any retry. Treat missing history as uncertain. Re-enable optional providers with explicit remaining limits only when reconciled. Resume projects individually, then native loops. Record the selected authority and any lost writes since backup.

For an aborted cutover before any replacement writes, isolate the replacement first. Run the same activation command on the stopped former primary using its own original fence ID, then reconcile. After any new writes, fail back only via a fresh backup from the current authority and repeat the process. Do not merge SQLite files or start a stale copy. For a release rollback use the matching previous source and pre-upgrade data in isolation, reconciling subsequent writes and credential changes before exposing it.
