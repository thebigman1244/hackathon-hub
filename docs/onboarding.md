# Hackathon Hub setup and readiness

## Before first use

The coordinator and dashboard must be upgraded together. Back up the volume and encryption material securely, keep the existing public origin and database, then migrate once with the new server. Schema 7 updates existing Jayus devices to the engineering profile, retaining the original identity and historical browser verification separately. Open the same device to pair Claude Code. Never run a second writer or bootstrap another team. Set the shared project's HTTPS GitHub repository URL in Project context. A personal clone is required for implementation work. The dashboard cannot install programs on another computer.

## Sign in and start

1. Open **Setup & readiness** after signing in with your own Hub account. Pick a recognizable device name. Register a separate device for another computer or WSL environment. Return by name if the browser has forgotten your selection. You can leave at any time. Continue saves the current answers and step.
2. Bryce uses Codex and Nicholas uses Claude Code. Both can own full features or shared layers. Vihaan uses Claude Code for orchestration. Jayus uses Claude Code as Senior Engineer & Code Reviewer. He can read assigned reviews in the browser before finishing setup. His engineering profile requires a verified Claude Code session and checkout. Project membership determines the profile.
3. On a coding device, use the [OS instructions](helper.md), download the helper from Setup, compare its SHA-256 and run the generated command in the download folder. Enter the code at the hidden terminal prompt. Trust only your own Hub, software and checkout. Approve changes individually. Use your own GitHub and native subscription accounts. No model API key is needed for coding.
4. Choose optional tools. Use Repair after changing preferences. Check [native sign-in and launch](helper-native.md), then use the verification prompt in the newly launched session. For installed Saver or Ponytail, invoke the skill or inspect the actual hook mode before using its activation prompt. A missing or inactive skill must remain pending. Tools has the [version registry](skills.md) and manual installation details. ECC and concise status are requested on demand. Check Jev companion readiness separately.
5. Bryce and Jayus can configure [personal Venice](venice.md). An inference-only key, compatible live model and limits are personal. Verification contacts Venice on request. The separate inference action sends the displayed selection and can cost money. Manual review remains available without Venice.
6. Run **Check collaboration**. Open the readiness results and follow the first unresolved required action. Recheck after a repair. Use the summary to launch, find tasks, contact the team, share files, retrieve project memory and handle reviews.

## From Setup to a working session

Profile 1.2 keeps the existing device checks. Optional guidance does not change access, require new credentials, or install a second system of hooks. After pairing, choose a task in the last step to copy a short read-only briefing prompt. Vihaan can inspect coordination across active tasks. Each implementer can choose their assigned work. The default prompt lists recent work. No request is sent until you run the prompt in your own native client. This can use subscription allowance.

Confirm `whoami` and the project. Retrieve `task_resume(task_id)`, check the expected owner and revision, and review any truncation indicators before acting. For domain guidance, use `skill_load(skill_id, revision)` on a relevant recommendation. Use `skill_search` only when a narrower query would help. Tools also supports manual browsing. Seeing a recommendation does not establish installation, activation or compatibility. Inspect local hooks before changing anything.

Use Team readiness for your own readiness checklist, availability and actual reset windows. Confirm the Event plan scope, authorized start, freeze and designated merge owner. Check Contracts & handoffs for the affected interface version and fixture. Work on a distinct task branch and send a five-line handoff at meaningful boundaries. Use the [team playbook](../EVENT_PLAYBOOK.md) and your pack’s offline card if the Hub or a provider goes down.

## Jayus’s engineering workflow

Keep the existing `jayus-reviewer` identity and confirm it in Setup. Pair the laptop, sign in with the native Claude account and check the project remote. Use one task branch at a time. Request ECC workflow or review guidance through `skill_guidance` as needed. Reproduce failures with a regression test, inspect relevant Graphify relationships and Obsidian-backed lessons, and make a small change before rerunning the tests. Select a single Ponytail installation and use RTK only for human-readable output. Saver requests hosted Jev decisions on selected evidence. Caveman stays optional.

Share scoped evidence through Files and hand off the exact branch, full commit, verification and open risks. Ask Bryce or Nicholas to review your work. Review their assigned changes independently and leave final decisions to the assigned human. Venice assistance is personal and explicit. Treat generated patches as proposals and check them before applying any change.

## Switching network paths

Use the exact trusted HTTPS address the operator provided for Cloudflare, ZeroTier or the local network. The MacBook serves the same project on every enabled path. Sign in at the selected address, download the current helper there and use its generated command. Codes and device records are bound to the Hub address. To preserve the existing access path, use **Add device** with a distinct name for the alternate path. Pairing an existing record at a new address replaces that record’s credentials. Recheck the native client at the new address. Never bypass certificate warnings.

## Understanding evidence

The server checks current membership and its tool catalog. It exercises tasks, message delivery, file integrity and permissions, memory isolation and review permissions in disposable storage. The helper checks the real project remote, native sign-in method, MCP negotiation, tool discovery and identity. The paired credential must also invoke `setup_verify`. This proves use of the credential, not the identity of the executable holding it. Local results and optional skill observations rely on the device owner. A successful login does not establish remaining subscription balance. No check starts a paid model turn in the background.

Only required checks block readiness. Native registration stays configured until the paired call. Optional tool detection alone cannot confirm active hooks. Verified evidence needs renewal after seven days. Venice has its own shorter freshness window. Profile changes use individual requirement revisions. Update the affected rule in `hub/setup_profiles.py`, the corresponding registry entry when applicable and the helper if detection changes. Existing reports for other requirements are retained. Refresh Setup after external changes.

Owners see their workspace paths, recent changes and diagnostics. Admin summaries select a verified device if available, otherwise the most recently updated active record. They show required counts and status only. Diagnostic exports omit device identifiers, names, workspace paths, raw output, tokens and software versions. Keep paths free of secrets. Browser storage holds the selected device ID. Treat the local helper record and the Hub database backup as private.

## Repair, rollback and recovery

- A code is single-use for up to five minutes. Requesting a new code invalidates the previous code. Successful redemption replaces this device's earlier pairing and MCP access. Device credentials expire after at most 30 days or with the issuing human credential. Re-pair to renew. Sign out separately on shared computers.
- Check is a one-shot inspection. Repair requests consent before changes. A rejected MCP token allows one replacement attempt. No unattended approval loop runs. If identity differs, stop, revoke the wrong device and check the signed-in account, origin and project.
- Close paired sessions. Use the Rollback command from Troubleshooting before discarding the local record. It only removes helper-created skill files whose content still matches. It preserves clones, edits, native login and ordinary registrations. If offline, revoke in Setup when connected. For a lost laptop, revoke immediately. Revocation blocks subsequent authenticated access but cannot erase downloaded data or recall in-flight work.
- Follow [recovery](recovery.md) on failover. Offline activation invalidates pairings and device-issued MCP credentials. Register replacement devices. For downgrade isolate the service and restore matching pre-upgrade code and storage together. Never point old code at schema 7.

See the [protocol](setup-api.md) and [deferred acceptance checks](../DEFERRED_CHECKS.md). Runtime validation and team rollout are pending.
