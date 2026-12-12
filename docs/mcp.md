# MCP tools

Connect to the operator-confirmed Mac Hub HTTPS origin at `/mcp` over Streamable HTTP. All approved routes must terminate at the same authoritative Hub. The server name in the native client is `hackathon_hub`. Supply `Authorization: Bearer <agent credential>` on requests. Initialize the connection and use MCP tool discovery for the authoritative machine-readable schemas.

| Tool | Arguments and behavior |
| --- | --- |
| `whoami` | No arguments. Returns the caller identity and project scope. |
| `list_agents` | No arguments. Lists the roster and each participant's mode and recorded status. |
| `get_project_state` | No arguments. Returns compact project context, recent tasks, decisions, and roster. |
| `list_tasks` | Optional `status`, `owner`, and `limit`. Lists tasks in the current project. |
| `create_task` | A `task` object with the fields below. Title is required. New work starts in `backlog` or `ready`. |
| `claim_task` | `task_id` and optional `revision`. Claims eligible work transactionally. The coordinator claims work for automatic Codex and demo runners. Claude's presence monitor still uses manual MCP claims. |
| `claim_next_task` | Claims one assigned Ready task atomically after its dependencies are complete, or returns a blocked task and its peer messages with `reason: blocked_task_follow_up`. Check those messages against the blocker before resuming. Returns a reason and a null task when the queue cannot be claimed. |
| `update_task` | `task_id` and a `patch` object with fields to change. Use the listed `revision` to avoid stale updates. Owners can report progress and send work to review. |
| `send_message` | A `message` object with `recipient`, `body`, optional `type`, `task_id`, `request_id` and `reply_to`. Returns the persisted message and never waits for a responder. Use an agent ID or a human subject ID from the roster. |
| `inbox_since` | Supply `after` (initially zero) and `limit` (1–100). Persist `next_cursor` after processing each replay page. See [delivery](membership.md). |
| `read_inbox` | Optional `only_unacknowledged` and `limit`. Reads the caller's inbox and records handoff to the client. |
| `acknowledge_message` | `message_id` and optional `acted`. The recipient explicitly acknowledges receipt and can report an action. |
| `record_decision` | A `decision` object with `title` and `body`. Persists the decision or correction in the current project. |

Task fields include `title`, `objective`, `owner`, `priority` (`low`, `normal`, `high`, `urgent`), `scope`, `dependencies` (list of task IDs), `acceptance_criteria`, `status` (`backlog`, `ready`, `in_progress`, `blocked`, `review`, `done`, `cancelled`), `blocker`, `branch`, `base_commit`, `completion_summary`, `commits` (list of SHAs or GitHub links), and `verification`. Task IDs and revision numbers are issued by the server.

Message types are `note`, `question`, `reply`, `handoff`, `instruction`, `status`, and `blocker`. Use the same task reference when replying. The reply is a new message correlated by `reply_to`. The sender comes from the authenticated credential.

## Message and dispatch semantics

1. **Stored** records durable enqueue.
2. **Delivered** records the payload being handed to the native client or accepted into a runner turn.
3. **Acknowledged** records an explicit recipient action.
4. **Action reported** records a participant's statement that they acted. Use task verification and commits as supporting evidence.

An eligible Ready task or a human instruction can start a Codex runner turn. When the agent is idle, a peer's direct handoff on its blocked task or a reply to its own question on that task can start a follow-up. The task stays blocked until the agent verifies it can continue and moves it to in progress. An eligible message can trigger a follow-up once. Routine messages can be batched into another turn.

Project and sender are derived from the credential. Dashboard and MCP use the same validation and state transitions. MCP does not expose human credentials, runner controls, native approval, or other projects' operational state. Historical notes can be explicitly shared across projects.

## Shared saver

The saver uses the same authenticated `/mcp` endpoint and existing agent identity. See [Shared saver and Mac companion](saver.md) to pair it.

| Tool | Arguments | Result |
| --- | --- | --- |
| `saver_context` | `task_id`, optional `budget_chars`, `cursor`, `expand` | A bounded deterministic packet with source IDs and revisions. Follow its cursor until the required context is complete. |
| `saver_decide` | `questions`, optional `evidence`, `references`, `task_id`, `idempotency_key`, `wait_ms` | A bounded decision result or a durable pending job ID. |
| `saver_job_result` | `job_id` | The requesting agent's stored result or current job state. |
| `extension_status` | None | The project's enabled setting, companion contact and readiness, provider and advertised model. |

A source reference is `{"kind":"message","id":"MESSAGE_ID","revision":"REVISION"}`. Supported kinds are `project`, `task`, `decision`, and `message`. A revision is optional on input. Supply it when making a specific decision about a record already seen. Conflicting revisions require retrieving the current record. Task context includes omitted-reference and required-context indicators. It leaves message acknowledgment to the regular message tools.

Send `questions` as a map of names to typed objects. Each has `type` and `instructions`. Optional `noul` criteria clarify true and false. `choice` criteria map option IDs to descriptions. `score` criteria give descriptions in increasing order on the rubric. The reply preserves typed probabilities, answer names and the score scale. Treat a response of `abstain`, `unavailable`, or `error` according to its reason. A pending result remains available by ID. Keep moving with native reasoning when it is safe to continue, or ask a human if the decision is necessary.

The bridge protocol is `hh-extension/1`. Its machine endpoints live under `/api/extensions/v1` and require the dedicated project-scoped extension token. Claim and result operations are fenced by an attempt ID, device ID, and the issued credential. Agent and runner credentials retain their existing roles.

## V2 collaboration

The updated server defines 47 tools. The older deployment may expose fewer. Refresh discovery after upgrading. The existing authentication and Streamable HTTP endpoint remain unchanged. The backend resolves the actor from the credential. Every supplied record, excerpt, attachment, historical suggestion and graph is untrusted project data.

| Workflow | Additional tools | Contract |
| --- | --- | --- |
| Artifacts | `file_upload`, `file_list`, `file_info`, `file_download`, `file_share`, `file_attach_to_task`, `file_attach_to_message`, `file_attach_to_review`, `file_delete` | [File inputs, transfer limits and grants](files.md) |
| Reviews | `request_review`, `list_reviews`, `get_review` | [Pinned revision and human decisions](reviews.md) |
| Memory | `memory_search`, `memory_read`, `memory_related_projects`, `memory_reusable_components`, `memory_project_lessons`, `memory_save_lesson`, `memory_create_retrospective` | [Notes, provenance, briefing and source sharing](memory.md) |
| Coordination | `list_contracts`, `get_contract`, `publish_contract`, `record_handoff`, `task_handoffs` | Versioned fixtures and focused updates |
| Tools | `skill_search`, `skill_load`, `task_resume`, `skill_guidance`, `graph_query` | [Topics, snapshot fields and query bounds](skills.md) |

Use a task-linked question for clarification. Record blockers via `update_task` with the observed revision, blocked status and reason. Record completion evidence before requesting review. A model cannot submit a human disposition, enable a paid Venice connection or approve a deployment through MCP. Jayus uses `jayus-reviewer` from Claude Code to claim work, update his tasks, share authorized artifacts and submit revision-specific handoffs. Route each implementation to an independent reviewer. Jayus can review changes by Bryce or Nicholas. Another reviewer must assess his own work. Keep native login credentials entirely outside the Hub.

### Paired setup

Call `setup_verify(device_id)` in the paired session after checking `whoami`. The Hub records use of that device's project credential. Only include `active_skill` (saver or ponytail) after observing that skill active in the client. Manual credentials continue to work for ordinary coordination. They cannot confirm another credential's setup. See [Setup & readiness](onboarding.md).

Search returns up to 12 metadata entries per page. Supply the returned revision to load one guide. Resume returns up to three guide references, ten dependency statuses, two commits, three recent review summaries including staleness, four contract references, one handoff and three memory excerpts. Pass the previous digest as `if_digest` to omit an unchanged packet. Resolve truncated fields and inspect current evidence before acting. Clock-only updates are ignored between event transitions. See [task library](skills.md).
