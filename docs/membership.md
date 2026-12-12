# Team access and reliable delivery

The Hub uses one fixed team. Human dashboard logins are team-wide. Each project has a separate agent registration for each person, and a project MCP token cannot be used to fetch another project's tasks or inbox. Changing a displayed role or a selected model does not change authority.

| Member | Sign-in subject | Project agent | Authority |
| --- | --- | --- | --- |
| Bryce | `bryce` | `bryce-backend` | Human administrator, backend and integration owner, native Codex, optional Venice |
| Nicholas | `nicholas` | `nicholas-frontend` | Frontend, native Claude Code |
| Vihaan | `vihaan` | `vihaan-orchestrator` | Task coordination, native Claude Code |
| Jayus | `jayus` | `jayus-reviewer` | Senior Engineer & Code Reviewer, native Claude Code, optional Venice |

Vihaan plans dependencies and delegates according to task fit, availability and workload. Bryce, Nicholas and Jayus can all claim eligible implementation tasks, work on separate branches and submit evidence. A specialty does not reserve an entire layer of the project. Jayus uses the same native implementation permissions as Nicholas, including authorized project files, scoped memory, skills, Graphify and hosted Jev. Only the administrator can change the repository or integration owner.

Separate authorship from [review assignments](reviews.md). Jayus may review changes by Bryce or Nicholas. Assign Jayus's own changes to another engineer. Each reviewer decides as a human on a specific revision. No self-approval. A review decision confers no merge, deployment or admin authority. Git hosting permissions remain separate.

## Provisioning

Back up the Mac Hub before upgrading. The migration retains `jayus` and `jayus-reviewer`, updates the profile for existing projects and adds the identity only when missing. Existing credentials are preserved. Do not bootstrap an existing team. A fresh bootstrap issues individual dashboard, agent and runner credentials to all four members. For Claude Code, the optional runner monitors presence and Git state. Native Claude sessions handle permission prompts and execution.

Prefer [Setup](onboarding.md) for individual device access. If a credential is missing, the administrator can issue only the needed kind from a private terminal on the trusted Mac with the correct database configuration. Replace PROJECT_ID with the intended project.

```sh
uv run --locked hub credential issue jayus --kind human
uv run --locked hub credential issue jayus-reviewer --kind agent --project PROJECT_ID
uv run --locked hub credential issue jayus-reviewer --kind runner --project PROJECT_ID
```

Give each credential only to its owner over a private channel. Use the first in the dashboard login field and the second only for a trusted MCP client. The third belongs only in the optional local presence monitor. Do not place these values in review text, shared files, packages or chat. Venice setup is per human account. To disable a login or MCP token, use the same command with `revoke` in place of `issue`. Use `rotate` to revoke prior credentials of that subject, kind and scope and generate a replacement. Revoke MCP access separately in each project. Provider revocation is separate.

## Reconnect protocol

- Include a fresh stable `message.request_id` in `send_message` or `POST /api/messages` for each intentional send. Up to 100 letters, digits, underscores or hyphens are allowed. Retry with the same ID and content after a lost response. The same sender and project receive the original stored message. Changed content under that ID is rejected.
- Existing `read_inbox` calls still return messages. For ordered replay, start with `inbox_since({"after": 0, "limit": 20})` and persist `next_cursor` per project and agent only after processing each returned page. Continue while `has_more` is true. Deduplicate repeated pages by message ID. The cursor is a stored event ID, independent of unread and acknowledgment filters.
- Delivery records a client retrieval. It cannot certify comprehension. Call `acknowledge_message` after reading and set `acted` only when justified. Neither acknowledgments nor normal notes trigger a turn.
