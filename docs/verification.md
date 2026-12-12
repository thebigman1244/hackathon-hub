# Verification

These results predate the V2 implementation. See [deferred checks](../DEFERRED_CHECKS.md) for the new release.

The coordinator, dashboard, and runner were exercised locally on one macOS laptop. The checks used disposable databases and Git repositories. All 28 Python tests passed on Python 3.12 and 3.13. Starlette emitted a TestClient deprecation warning.

| Check | What ran | Result |
| --- | --- | --- |
| Bootstrap, permissions, rotation, and revocation | FastAPI, SQLite, actual CLI and browser sessions | Stable roster and scoped credentials worked. Wrong or revoked credentials, sender overrides, and access to another project's private data were rejected. Revoking a human credential invalidated its existing browser session. A browser-issued token authenticated a scoped MCP reply and was removed from the view when the administrator closed the dialog. |
| Task transitions and recovery | Python integration tests against SQLite and the HTTP application | Conflicting claims and cyclic dependencies were rejected. Project state survived coordinator restart. |
| MCP and delivery | Official MCP Python client over local Streamable HTTP | Tools were discovered and called with separate participant credentials. A send committed before response, with no recipient turn required. Delivery, acknowledgment and the correlated reply were recorded separately. |
| Claude presence monitor | Test HTTP runner heartbeats and official MCP wire requests | The monitor stayed unable to dispatch a turn while the participant retained manual task claims. |
| Runner lifecycle | Real local runner, SSE, SQLite and Git with demo simulated turns | Queued work waited while busy, pause held new turns, an interrupt progressed through pending and acknowledgment to a result, and reconnect reused durable checkpoints. An uncertain run stayed held for review. |
| Native Codex | Real local Codex CLI 0.176.0-alpha.10 and its App Server using managed ChatGPT sign-in | A minimal turn responded successfully. A second exercise dispatched a real coding task to the runner. Codex wrote the Python change and acknowledged and answered an MCP clarification. Another live turn was interrupted through the coordinator and the adapter confirmed cancellation. |
| Git handoff | Two actual local clones and branches with a common base | The Python unit test passed in Bryce's checkout. A scripted Nicholas checkout passed Node assertions for available, unavailable and request failure. Both changes had distinct commits. After the real Codex runner reconnected it independently reported the updated backend commit. |
| Three-person exercise | Browser plus live local Codex and MCP SDK clients standing in for Vihaan and Nicholas | Browser created a project, and the local setup exercised the two-task contract, direct replies, actual commits and tests, reconnect, and paused dispatch. |
| Dashboard | Chrome and live coordinator with browser automation | Tested 1440, 768 and 390 px widths, sign-in errors, projects, task creation and editing, filters, messages and delivery, pause/resume, diagnostics, theme, Escape, keyboard focus and reload. Automated axe checks on sampled views found no violations. |
| Production build and storage | TypeScript/Vite, Python wheel, and local Linux arm64 Docker | Dashboard and wheel builds passed. A fresh container bootstrapped on an attached volume. A replacement container authenticated the same test account and showed its persisted task. |

## Dashboard review

- Hard gate passed. The Chrome walkthrough used real endpoints, checked keyboard focus and error states, and traversed all views across laptop, tablet and phone widths. The displayed status and timings came from coordinator and runner records.
- Visual treatments passed. The color, type and spacing decisions are recorded in the [dashboard design](../frontend/DESIGN.md). Motion is limited to control feedback.
- Layout passed. The roster facts stay comparable across stacked and side-by-side layouts. Work records and activity use layouts that fit their content.
- Interaction passed. Browser exercises verified admin and member controls, light and dark views, online recovery, and persistence after reload. Simulated events tested the visible interrupt lifecycle.

## Local timings

These are observations from one laptop and one live coding turn. The coordinator and runner communicated over loopback. Model latency varies by model, work, and provider load.

| Measurement | Observed |
| --- | --- |
| Server processing and HTTP round trip for a durable enqueue | Medians of 1.18 ms and 1.59 ms across 12 local sends using a reused HTTP connection |
| Ready task to runner dispatch | 313 ms, measured on the coordinator clock |
| Runner claim request round trip | 2.64 ms |
| Native startup and auth checks | 419 ms |
| Accepted message delivery report round trip | 2.23 ms |
| First native response and full coding turn | 1.87 s to first text, and 58.08 s for the runner's full execution window |

The server also records elapsed time from message creation to explicit acknowledgment. That interval reflects how long the recipient took to respond. It is separate from the HTTP duration and has no cross-laptop clock subtraction.

## Railway verification

The update deployed successfully on December 11, 2026. Railway reports one running instance and one ready volume at `/data`. All three human credentials authenticated the dashboard, all three agent credentials discovered the 11 MCP tools and returned their matching identity, and all three runner credentials opened authenticated event streams. The server rejected unauthenticated API and MCP access and a cross-origin request. The Docker build, local Python wheel, lint, and the production frontend build passed. [Deployment](https://railway.com/project/2396384e-9371-4840-8418-54e6d9468a5e/service/7ff3c268-6f46-41c0-ac5a-dfee4d78abe3?id=5909e500-6620-45b1-9f81-646726c9279f)

Chrome created **Availability Exercise (Railway verification)**. Scripted MCP SDK clients used temporary credentials for each role. They recorded the contract, assigned two tasks, captured two real Git commits and their tests, delivered and acknowledged a clarification, and sent a correlated reply. The local presence monitor reported its Git commit, disconnected, and reconnected. Global dispatch was paused for the exercise project. After a Railway restart, the tasks, messages, planning decision, runner history, and pause were still visible. Chrome checked all six authenticated dashboard views at 390, 768, and 1440 px.

The backend exercise commit was `5d853bf376fed72b6085336795fde9d64af75b44` and the frontend exercise commit was `e4ca6b5809caff72471c7a371381b6a2aeb7a6bd`. The separate branches share base `72fd79d75c0e368df3d5d7a727e69aab1b1fd03a`. The experiment used local clones. A single hosted MCP enqueue took 316 ms round trip with the recipient idle. The first SSE data took 57–80 ms in three post-deployment dashboard checks from the same network.

## Remaining live checks

Claude Code was unavailable on the verification laptop. Vihaan and Nicholas need to check their interactive subscription settings and run the manual `whoami` and reply exercise from their laptops. Native Windows, WSL, and the three-laptop exercise against the production coordinator remain to be tested.

The automatic adapter relays Codex cancellation and reports native approval blockers for local handling. Manual mode depends on a person starting each turn. The runner checks available native usage signals and requires the operator to review account-level billing controls before use. Provider quota and subscription prices are outside the dashboard.

## Shared saver verification

The saver was implemented in the existing Python Hub. OpenRouter lists the pinned Jev decision model with TypeSafe as a serving provider. The integration uses the OpenRouter Decisions endpoint by default. The explicit direct TypeSafe option uses System One. Neither decision transport is used for Codex or Claude Code inference. [OpenRouter Jev](https://openrouter.ai/typesafe/jev-1.14-20261014) · [Decisions API](https://openrouter.ai/docs/guides/features/decisions) · [System One](https://docs.typesafe.ai/api/system-one)

- **Migration.** Started the updated app against a disposable database produced by the earlier v2 wheel. Confirmed the existing project, task, and message survived. All three fixture identities authenticated with their original credentials. Opened the private pre-migration backup, confirmed schema v2 and ran SQLite's integrity check. Saver remained disabled until selected.
- **Bridge.** The integration used the official MCP SDK with separate Bryce and Nicholas fixture identities, real loopback Hub HTTP, and the companion's actual worker. A task message was resolved by reference and sent to a fixture for OpenRouter's Decisions endpoint. The answer reached the requesting agent and dashboard with its source ID, model, and usage. A companion restart reused the cached decision without another provider request.
- **Recovery and limits.** Regression tests cover scoped extension credentials, context pagination and revisions, malformed and uncertain decisions, known billing or availability failures, concurrent reservations, uncertain request recovery, fencing of late results, and operator reconciliation. No provider charge was incurred during these fixtures.
- **Browser and Mac.** The production frontend build passed. The dashboard and local panel were checked in Chrome at 390, 768, and 1440 px. Browser tests cover pairing access, secret entry, provider selection, preferences, enable and pause, result provenance, cancellation, and deliberate retry. An actual Mac launcher session opened the loopback panel and shut down via **Quit app**.
- **Native guidance.** Codex CLI 0.176.0-alpha.10 listed, installed, and removed the pinned Ponytail plugin in a disposable profile while preserving the MCP configuration. Isolated hooks were tested with both event formats. Effective modes for personal sessions are unverified.
- **Benchmarks.** The harness prepared isolated, pinned worktrees and recorded a passing fixture plus a timed-out trial. No live four-arm comparison has been run. Native token and savings figures are unavailable.

## Live Saver rollout

The Mac companion completed one real Jev decision through OpenRouter using dummy evidence in the local test Hub. The typed answer was `0.98`. OpenRouter reported 310 input tokens, 20 output tokens, and a charge of USD `0.00001302`. The resolved model was `typesafe/jev-1.14-20261014`.

Deployed the Saver to Railway, verified that the earlier project, task, message, and decision IDs remained present, and paired the Mac with **Hackathon Project** using a dedicated extension credential. Chrome confirmed that the authenticated Saver view showed **Ready** and **OpenRouter**. The original agent credentials for Bryce, Nicholas, and Vihaan authenticated against the same MCP URL and discovered all 15 tools through the official MCP SDK. [Railway deployment](https://railway.com/project/2396384e-9371-4840-8418-54e6d9468a5e/service/7ff3c268-6f46-41c0-ac5a-dfee4d78abe3?id=33869bc3-391e-4c19-b1be-67f366cb4b92)

Native clients still start manual turns. Personal native sessions and their active Ponytail modes need participant verification. Managed Codex session work is a separate milestone. There are no live benchmark savings figures.

## Activity and usage

- A disposable Hub received live turn events, elapsed time, and nonzero input and output counts from the installed Codex CLI using its existing ChatGPT sign-in. Claude's documented OTLP payloads and the local collector were exercised with fixtures. Verification of a teammate's actual Claude CLI session is pending.
- The official MCP client exercised successful and failed calls. The dashboard counted both and kept tool arguments and unregistered tool names out of activity. Tests covered project isolation, credential expiry and revocation, concurrent retries, redaction, and the v3 database migration.
- Chrome exercised live updates, project switching, reporter download, and revocation at desktop, tablet, and mobile widths. The production frontend and Python wheel built successfully.
- After the Railway rollout, all three original MCP credentials could still discover the tools and a real Hub call appeared in **Activity & Usage**. Chrome verified the signed-in reporter download and **Ready** Saver state. The original projects and agent modes survived the migration. [Railway deployment](https://railway.com/project/2396384e-9371-4840-8418-54e6d9468a5e/service/7ff3c268-6f46-41c0-ac5a-dfee4d78abe3?id=030a18dd-73e3-4523-85c8-d60de2c5e254)

## Brief distribution and auto-start

- Chrome exercised drafting and queueing assignments, revising the proposed titles, preserving the original brief, and displaying the work on the task board. The browser workflow passed at 390, 768, and 1440 pixels. The default two-person team assigned the login implementation to Bryce and Nicholas.
- Tests proved that a connected simulator runner starts distributed Ready work. The real MCP claim endpoint gave an idle Claude identity one assigned, dependency-ready task even with its optional presence monitor disconnected. Concurrent calls did not claim twice. This tested the server side of the Claude watcher without starting a teammate's own CLI.
- The live Railway service authenticated the original MCP credentials, observed their requests, and produced the intended two-person login preview. The release preserved existing projects and agent modes. [Railway deployment](https://railway.com/project/2396384e-9371-4840-8418-54e6d9468a5e/service/7ff3c268-6f46-41c0-ac5a-dfee4d78abe3?id=bdb35a19-33d0-47b0-a5b7-2d09734d955c)

## Handoffs and live runner progress

- The backend tests covered one follow-up per task-linked reply or handoff, Ready-task priority, project and agent pause, concurrent claims, and cross-task isolation. Runner tests exercised live app-server progress and blocked-task prompts.
- The production Codex runner picked up Nicholas's existing replies and started a follow-up on the Idea Board backend. Both Railway and the local Terminal view received native tool phases during the turn. [Railway deployment](https://railway.com/project/2396384e-9371-4840-8418-54e6d9468a5e/service/7ff3c268-6f46-41c0-ac5a-dfee4d78abe3?id=2eab8f3f-936b-487d-baeb-8826ab3a136f)
