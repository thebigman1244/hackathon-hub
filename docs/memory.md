# Team memory

Open **Memory** in the signed-in dashboard. Records belong to a project. The Hub retrieves selected historical evidence on request. It never runs a model for routine capture, changes model weights or promotes a note into a client instruction.

## Capture and reuse

- The initial upgrade imports the current project brief, architecture, decisions and latest blocked, review or completed task snapshots. Imported snapshots without an original actor are attributed to `hub-import`. No missing event history is reconstructed.
- Subsequent project context changes, recorded decisions, blocked tasks, submissions, completed work and human review decisions generate records in their source transaction. Task checks and results are participant reports. A human disposition records a decision, never an independent test result. Direct messages, raw review material, model output and provider settings are excluded.
- Use **Add lesson** for a lesson, component, strategy, fix, runbook or handoff. Label observations, hypotheses, model suggestions and human feedback. The last label requires a human session. Fixes require a reported observation and a check with its result. Neither is an independent guarantee. Include reuse constraints such as dependency versions, event policy or license conditions. Attach a task where possible. Record deployment problems, reusable fixes, presentation feedback or competition results only when supplied. Keep observations separate from recommendations. Suspected secrets and long opaque strings cause omission of automatic fields or rejection of a submitted note. These heuristics can miss unfamiliar formats or reject innocent technical terms. Keep all credentials out of project content and notes.
- Use **Cite** on one to eight current-project records, then **Write retrospective**. The six answers are supplied by a participant and saved with immutable evidence IDs. Include contrary evidence and mark uncertain causes. This is a source-linked assessment, never a generated guarantee.
- To correct a lesson, the original author opens its latest version and chooses **Revise record**. To roll back, select **Include older versions**, open an earlier lesson and choose **Restore as a new version**. This appends a copy after checking the latest ID. Older notes remain available. For automatic records correct the underlying Hub data. For a retrospective submit a new assessment. No note changes deployment authority or permanent instructions.

## Checkpoints and maintenance

Use a separate Hub project for each event. Source references identify the project record and event. Replaying an automatic capture with the same source and series reuses the stored version. New interface versions record the contract ID, version, summary, owner and digest. Example fixtures stay in Contracts. Structured handoffs record bounded team-visible updates and the task revision. Ordinary direct messages stay outside the vault. To correct a structured handoff, submit another one against the current task.

The Hub captures marked or reopened milestones, freeze decisions, emergency grants and withdrawals, and release decisions. A recorded release decision does not imply deployment. Verify the current task and review before acting. When resuming a task, the Hub can retrieve up to three recent task-linked reports or decisions from the current project. Handoffs travel separately to avoid repeating the same context. This lookup never reads provider conversations or prior project notes.

**Check for duplicates** compares up to 300 recent records in this project. It proposes up to 12 comparisons, flagging superseded versions and exact matches of category, title, body and revision. Inspect the source of each pair before consolidating. Keep superseded notes in history as an archive. No automatic deletion or rewrites occur. Open a record for a SHA-256 digest of its stored title, full body and Git revision. This identifies content and provides no assurance about its accuracy.

## Project boundaries and retrieval

Project MCP credentials read their own records by default. An administrator may choose **Share project memory** in a source project. This publishes that project's existing and future generated records, including history, for retrieval by identities present in both rosters. Review content first. **Stop sharing across projects** withdraws future retrieval through other projects. It cannot recall exported copies. Existing dashboard access to a project's own data remains unchanged.

Choose **Prepare briefing** or select **Pre-hackathon briefing** under Collection. It uses the search terms or a bounded portion of the current brief against other explicitly shared projects. Matching uses up to ten distinct terms, counts literal substring matches, then orders by recency. Empty terms return recent records. The briefing considers at most 40 matches, skips duplicate content in the same source project and returns up to three citations per project with any recorded reuse constraints. Recurring terms across projects are leads for investigation. Check the referenced source, revision, assumptions, current rules and dependencies before reuse. A missing match says nothing definitive about the project.

The authenticated MCP tools are available through the existing Hub endpoint.

| Tool | Inputs and output |
| --- | --- |
| `memory_search` | Optional query, category, limit 1–20, history and offset. Returns excerpts and record IDs. |
| `memory_read` | One permitted note_id with source, timestamp, author, revision and bounded body. |
| `memory_related_projects` | Optional query and limit. Returns briefing excerpts, related projects, citation IDs and recurring terms. |
| `memory_reusable_components` | Optional query and limit across permitted component records. |
| `memory_project_lessons` | Optional query and limit, current project lessons only. |
| `memory_save_lesson` | lesson with title, observations, optional suggestion, category, task_id and replaces for revisions. Categories are LessonsLearned, ReusableComponents, Strategies, Handoffs, Fixes and Runbooks. Optional fields include basis (reported, hypothesis or proposal), constraints and verification. |
| `memory_create_retrospective` | retrospective with evidence IDs and six answers in order covering successes, failures, causes, effective approaches, reuse and changes. |

Dashboard search sends a JSON body to `POST /api/memory/search?project=…`. Read status at `GET /api/memory/status?project=…`. Retrieval counts sum UTF-8 title and body bytes returned by the memory layer, excluding metadata and transport overhead. They include dashboard reads. They do not estimate model tokens.

## Obsidian and recovery

SQLite owns generated records. On the authoritative host, use a private local database directory on a filesystem supporting hard links. Open only the sibling `HackathonMemory` folder as a vault in Obsidian. Demo mode exports to `DemoMemory`. On the MacBook this directory belongs next to the live database. For offline recovery use a private Markdown copy from a protected backup. No background laptop sync is configured. Filesystem access covers every project, so restrict it to trusted operators.

A worker checks for pending exports every five seconds and processes up to 100 per batch. Generated paths use `<category>/<project ID>/<note ID>.md` beneath the dedicated root. The worker creates folders as needed, refuses symlinks, writes a private temporary file and publishes via an atomic create-only link. Literal indented content stays inert in Markdown. The dashboard uses text rendering. Keep third-party plugins disabled for untrusted content. The Hub creates the HumanNotes directory and never indexes, executes or edits its contents.

Use **Verify and export** as an administrator to recheck the selected project. Identical bytes are accepted. Changed files remain untouched. Preserve conflicting edits separately in HumanNotes, remove the conflict from the generated path and retry. Fix ownership, free space or filesystem support before retrying errors. Counts reflect the last export check. Set `HUB_VAULT_EXPORT=0` and restart to pause Markdown writes. Unset it and restart to drain pending records. Database capture continues while exports are off.

Follow [the recovery runbook](recovery.md) for off-device backup and fenced restore. Include HumanNotes separately from the database. Never point a second writable Hub at the same data. After recovery compare source revisions and run **Verify and export** for each project. Markdown alone cannot restore permissions, files or active work.

## Deferred checks

On disposable data later, verify seeded capture, omitted credentials, owner-only revision conflicts, cross-project opt-in and revocation for each MCP identity, bounded retrieval, accurate citations, interrupted writes, symlink refusal, manual edits, missing files, dashboard accessibility, export isolation and recovery. Isolated SQLite tests cover bounded retrieval, recorded checks, source sharing, duplicate suggestions and Markdown capture. Multi-member behavior, browser inspection and remote recovery remain unverified.
