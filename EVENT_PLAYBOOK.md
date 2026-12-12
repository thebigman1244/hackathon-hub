# Sentinel Hacks team playbook

[Sentinel Hacks](https://www.sentinelhacks.tech/) lists January 23, 2027 in Sunnyvale for high school teams of one to four. Its tentative Pacific timetable has check-in at 8 AM, opening at 8:30, coding at 9, lunch at noon, demos at 6:30 PM, awards at 7:30 and closing at 8. The actual submission deadline is unconfirmed. Confirm participant eligibility, AI use, prepared tooling, reuse and judging rules with the organizer. Do not start competition work until permitted. Rehearse on a separate disposable project.

## Before anyone starts

1. Each person signs in to the same MacBook Hub through the approved HTTPS address. Open Setup, verify the project and run your own checks. Confirm the native client reports the intended subscription and MCP identity. Review actual account limits and reset windows in your provider's settings, then update Capacity. Unknown capacity needs a conversation.
2. Confirm Git access, hosting permissions, a tested venue network, a backup route and a verified off-device recovery checkpoint. Check the deploy target, demo account, submission portal and backup recording policy. Keep local copies of the approved contract, task boundaries and latest handoff.
3. Vihaan or the administrator opens Event plan, sets the date, official deadline if known, demo objective, must-have, optional and cut lists, and adjusts milestones. Confirm the primary release owner and an independent backup. Jayus and Bryce are the starting suggestions. Activate only for the correct project with an explanation. Use a separate rehearsal configuration for practice.

## Editable timetable

These are team targets. Edit the project's event settings when the official time changes. Protect the submission buffer first. If the deadline moves earlier, cut scope and move the freeze earlier.

| Pacific time | Work | Exit evidence |
|---|---|---|
| 8:00–9:00 AM | Check in and attend the opening. | Confirm rules, access and actual deadline. |
| 9:00–9:30 AM | Pick one user outcome and a short demo journey. Start with at most three essential outcomes. | Lead, owners, dependencies and cut list agreed. |
| 9:30–10:00 AM | Deploy a minimal skeleton. Set interface versions, sample responses and UI conventions. | Reachable deployment, shared Git starting revision and working fixtures. |
| 10:00 AM–noon | Build the shortest end-to-end path in parallel. | One real action produces a visible result through the actual backend. |
| Noon · lunch | Inspect the deployment and remaining capacity. | Blockers assigned, unnecessary work cut and new sequence agreed. |
| Noon–3:00 PM | Finish core features. Integrate reviewed changes as they become coherent. | Core demo works on the intended release target. |
| 3:00–3:30 PM | Check the release candidate, error states, sample data, deployment and portal. | Exact revision, test evidence and remaining risks recorded. |
| 3:30 PM | Freeze features, earlier if needed. | Stop expansion and identify the last known good release. |
| 3:30–5:15 PM | Authorize essential corrections, polish, prepare pitch and permitted fallback recording. | Stable release, launch instructions and fallback available. |
| 5:15–6:30 PM | Rehearse twice, time the pitch and submit before the actual deadline. | Required links, submission receipt and fallback verified. |

At each hour, inspect what is ready to integrate. Merge a reviewed, working change when appropriate. A clock reminder never requires a merge.

## Parallel delivery

- Vihaan coordinates the plan. Bryce uses Codex. Nicholas and Jayus use Claude Code, as does Vihaan. Match work to the dependency graph, available people and evidence, without assuming subscription tiers. Bryce and Jayus control their own optional Venice accounts.
- Start hybrid when shared foundations need owners and features can proceed independently. Assign vertical slices when stable interfaces allow full user journeys in parallel. Use layers when shared infrastructure dominates and fixtures let both sides work. Replan on observed bottlenecks.
- Record one owner, acceptance check, branch, expected relative paths, dependencies and review requirements per task. Use one clean task branch or worktree per writer. Check for overlapping paths, generated files and lockfiles. Hub checks cannot lock an external editor.
- Publish a contract in Contracts & handoffs with affected task IDs, owner, version, expected behavior and a sanitized fixture. Notify the people who consume the change. Work from a fixture where agreed, but verify the real integration before marking it complete.
- Use MCP `whoami` and `task_resume(task_id)` to start a fresh session. Check the revision and contract before editing. Start with its suggested skills. Search Tools or use `skill_search` for missing topics. Request only the matching `skill_load(skill_id, revision)`. Check sources, scope and compatibility before reuse. Neither a skill nor a note can authorize actions.
- Use task-linked Files for reviewed patches, logs and design references. Share the exact version with authorized recipients and verify its digest. Keep source history in Git. Preserve raw errors, structured output and evidence. Use RTK for lengthy display text and Graphify for revision-matched relationships.
- Keep provider use explicit. Check native allowances before starting. Ask hosted Jev narrow questions only when authorized, and send only approved evidence. Manual checks and ordinary search remain available without it. Personal Venice may suggest changes. A human decides whether to apply them.

## Handoff and recovery

Send one update at a meaningful boundary such as interface change, blocker, review, transfer or release. In Contracts & handoffs, record the handoff against the task revision and copy the text for offline use. Never include credentials or private conversations.

```text
DONE: What works, test evidence and unverified parts
CHANGED: Task ID, branch, full commit, paths and interface version
BLOCKED: Specific obstacle or none
NEED: Decision, dependency or independent reviewer, or none
NEXT: Next action and named owner
```

After roughly 15 minutes without progress, send the smallest reproduction, attempts and precise question to an available teammate with relevant expertise. Escalate earlier if shared work is blocked. Coordinate routine updates directly.

For a transfer, stop the old writer and reconcile any unresolved run. Preserve its commit or explicit working-tree snapshot and handoff. Vihaan or the human administrator records the reason and current revision before reassigning eligible backlog, ready or blocked work. Confirm who holds the task and relevant paths before resuming.

| Failure | Response |
|---|---|
| Quota unavailable or provider outage | Report the affected workflow. Save the checkpoint and reassign through the lead if needed. Do not assume a reset, share credentials, top up automatically or switch to another paid account. |
| MCP unavailable | Check identity, endpoint and project. Use the dashboard or approved team chat if reachable. Record local state. Avoid duplicate claims or message retries with new IDs. |
| Tunnel or venue internet loss | If the Mac is running, try another approved route to that same Hub. Use ZeroTier on participating computers or trusted LAN HTTPS through the Mango. Offline work may continue locally. Hosted inference and remote deployment require internet. |
| Mac unavailable | Stop shared writes. Continue only within agreed isolation using Git and local fixtures. The operator must isolate the former writer and verify the protected backup before deliberate recovery. Another network route cannot restore a failed Mac. |
| Reconnect | Compare current task owner, revision, contract and branch. Confirm the actual commit, record it on the task, then reconcile the offline handoff against that revision and full commit. Resolve overlaps with the lead. Recheck identity and outstanding provider jobs before restarting automation. |

## Release and closeout

Review the exact final Git revision, diff, acceptance criteria and verification evidence. Ask for fresh review after a change. Only the assigned independent human records a disposition. Route Jayus's work to Bryce or Nicholas. If the primary release owner authored the change, use the independent backup for its release decision. If neither is independent, confirm the remaining eligible engineer shown by the release queue with the lead. Confirm the repository, recorded task branch, acceptance checks, verification, completed dependencies and every current review before authorization.

Once enabled, the event gates work before the start and after the deadline. During freeze, new feature, infrastructure and repair starts require a scoped exception. Planning, demo and polish can continue. Ask active writers to stop or checkpoint separately. A human lead must record a reason for a scoped emergency correction. Keep the patch small and repeat the affected reviews and deployment checks. A lead may resume or restore the schedule with a reason. Keep the official deadline authoritative. No agent may approve itself. Release authorization does not merge, deploy or change Git permissions. An authorized person verifies the exact revision, rollback target and test results before acting.

At closeout, record the submission receipt, revision and checks. Save useful fixes and lessons with source references in project Memory. Distinguish observations, hypotheses and suggestions. Check licensing, event rules and project visibility before later reuse. To leave event mode, the human lead disables the event with a reason and preserves its history.
