# Hackathon Hub V2 implementation status

**Setup & readiness** — [Start the guided wizard](docs/onboarding.md) after upgrading the dashboard and coordinator together. Schema 7 updates the engineering roster, retaining existing subjects and device records. Jayus needs native Claude Code evidence for engineering readiness. Live verification and rollout are pending.

Prepared December 11, 2026. Local source, builds and isolated checks only. No production migration, provider traffic, local client installation or deployment was performed during this pass. Historical results in docs/verification.md apply to earlier builds.

## What changed

| Area | In the checkout | Still requires verification or setup |
| --- | --- | --- |
| Coordinator | Existing FastAPI, SQLite, MCP and SSE retained. Schema 5 adds artifact storage, vault records and encrypted Venice profiles. Existing databases get a pre-migration SQLite copy. Jayus joins bootstrapped projects idempotently. | Validate a disposable upgrade, retain each original credential and issue missing access only. Human sessions cover the fixed team across projects. Agent credentials are project scoped. |
| Collaboration | Durable inbox replay, duplicate send protection, 47 declared MCP tools, task list and board, conversation filters, owner-controlled file versions, explicit sharing, SHA-256, attachment links and downloads. | Verify concurrency, size limits, link access and restored byte equality. No malware scanning or automatic source commits. Keep secrets out of uploads. |
| Reviews | A task’s last full commit ID pins a review. Human decision, line findings, advisory and follow-up have separate actions. Changed task versions or repository URLs block decisions. | Compare submitted excerpts against Git manually. No automatic repository fetch, external branch watcher, CI verdict, merge or deployment. |
| Providers | The existing native subscription paths and outbound Mac companion remain. Jev has typed evidence checks, ranking and native fallback. Personal Venice controls for Bryce and Jayus include encrypted storage, live catalog code, output cap, requests and estimated spend reservations. | Configure a separate host key and per-person Venice keys. Each paid submission needs authorization. Unknown charges stay reserved for the UTC day. No account, pricing, catalog or inference validation ran. |
| Knowledge | Source-linked milestones, versioned lessons and retrospectives, scoped Markdown, conflict handling, bounded retrieval and a cited briefing. | Cross-project sharing defaults off. Retrospective answers, outcomes, handoffs and reusable lessons need participant input. The briefing uses term matching. HumanNotes are preserved without ingesting personal vaults. |
| Tools | Native Ponytail preparation, timestamped operator reports, selected ECC checklists, optional concise status guidance, selective RTK output preview and local Graphify AST indexing with explicit excerpt publication. | No laptop changes. ECC and Caveman are on-demand adaptations. Operators install optional local tools, review excerpts and attest to the version and observed activation. |
| Dashboard | Redesigned light and dark workspace with overview, assignments, tasks, messages, reviews, files, memory, tools, account settings, repository, diagnostics and activity. | No rendered inspection yet. Verify accessibility, errors, live updates, multi-tab account changes and reconnects. |
| Measurements | Activity shows opt-in native reports, tool counts, MCP context text bytes, mean start-to-done time, returns from review and reported Jev latency, failures and retries. Saver and personal Venice usage stay separate. | Missing native reports are unknown. Byte counts do not measure tokens. Task checks are self-reported. Independent correctness comes from the benchmark acceptance script when run. No savings claims. |
| Recovery | Snapshot, manifest checks, transactional write fence, offline restoration and deliberate activation. Mac process controls and three HTTPS routes to one writer. Settings reports observed dashboard requests by route. | Backups need encrypted off-device storage, an independently kept digest and a separate master key. No automatic leader election. Network and restore exercises are pending. |

## Build evidence

The locked dependency check, Python compilation, Ruff lint and formatting, Python wheel build, TypeScript check and Vite production build succeeded locally. 88 targeted tests passed on isolated fixtures, including authenticated MCP discovery and reconnect, identity and file permissions, review, event, workflow, onboarding and library checks. Starlette emitted a TestClient deprecation warning. All 12 selected routing examples matched. Individual exported guides in that sample measured 1,157–1,334 UTF-8 bytes against 213,314 bytes for all 172 documents. These figures do not measure model usage.

[Sentinel changes](docs/sentinel.md) include an opt-in event plan and release queue, contracts and handoffs, capacity, flexible distribution, scoped claims and task-specific retrieval. No production settings were changed. All four devices still need individual confirmation. The full suite, browser inspection, team rehearsal, live inference, paired performance comparison, rollout and recovery drill remain pending.

## Launch and access

From the source directory use Python 3.12–3.15, uv and Node 24. For an isolated local preview after the deferral, use a new demo database on loopback.

```sh
uv sync --locked
npm --prefix frontend ci
npm --prefix frontend run build
uv run --locked hub demo --port 8765
```

Open [the local dashboard](http://127.0.0.1:8765/) with the demo human credential printed once in the private terminal. Demo uses a separate database, simulated clients and no live Venice. Do not point existing agents at the preview.

Before a live upgrade complete the [deferred checks](DEFERRED_CHECKS.md). Preserve existing credentials, encryption material and database. Verify a protected off-device backup and pause the old writer before any cutover. Use the [Mac deployment guide](docs/deployment.md) and [recovery controls](docs/recovery.md). Never bootstrap a second live team.

- Bryce uses Codex. Nicholas, Jayus and Vihaan use Claude Code. Supply the configured Mac HTTPS address with the [four role packages](docs/team-packages.md). Each person signs in locally and verifies the assigned project and device. Preserve existing credentials. Use [membership instructions](docs/membership.md) for missing credentials only.
- Vihaan coordinates three implementation workers. Jayus can own implementation or independent review. His own work routes to another engineer. Approval needs the assigned human and a current revision. The Hub relies on recorded Git ownership and human inspection of the actual change.
- Configure optional [Venice](docs/venice.md) individually for Jayus and Bryce. Only explicitly submitted review findings are shared. Configure the [Jev companion](docs/saver.md) on the hosting Mac with the existing hosted provider route. Keep coding subscriptions separate.
- Use [Tools](docs/skills.md) to inspect requirements and record observed activation. Configure source sharing and export in [Memory](docs/memory.md). See [MCP](docs/mcp.md) for the tool index.

## Disable or roll back

Disable Venice in Settings or remove the connection and revoke the key with the provider. Disable Saver and pause the companion. Stop local loops and hand managed sessions back to manual operation after reconciling active runs. Remove optional plugins using [native rollback](docs/saver-native.md). Withdraw graph excerpts and memory sharing. Set `HUB_VAULT_EXPORT=0` to stop automatic Markdown export. SQLite capture continues.

For a full downgrade, stop writes, retain a final V2 snapshot and isolate the new service. Return the prior code and matching pre-upgrade database to a fresh private directory without old WAL sidecars. A recovery-script snapshot contains a fence and must follow [offline restore and activation](docs/recovery.md) first. Older servers cannot enforce V2 fences. Never point an older binary at schema 7 or run both writers. Reconcile later work manually before admitting traffic. A pre-upgrade restore omits all subsequent changes.
