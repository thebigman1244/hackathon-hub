# Four-person onboarding

Once the operator confirms the upgrade, sign in to the dashboard at the operator-approved Mac Hub HTTPS address
and open **Setup**. Confirm your identity and project, then start or resume
setup on this device. The dashboard selects the current role profile and
requirements. Follow the wizard even if you have an older ZIP.

- Bryce, Nicholas, Vihaan and Jayus should download the helper from Setup on the
  computer running their coding client. Check its SHA-256 and follow the
  displayed command in that folder using Python 3.12 or later. Enter a fresh
  one-time code only at the hidden prompt. For remote access, run the helper
  on the host. For WSL, keep the helper, checkout and CLI in one distribution.
- Jayus needs his own Claude Code sign-in and paired project checkout for engineering readiness. He can inspect assigned reviews in a browser while setup is pending. Venice remains optional for Bryce and Jayus.
- Review each proposed change, finish native login and trust steps locally,
  then run the relevant local and collaboration checks from Setup. Return
  here to resolve outdated requirements or resume after interruption.

## Build and distribute the guides

From the Hub source, build the four ZIPs with Python 3.12 or later.

```sh
python3 scripts/package_team.py /path/to/new-output-directory
```

The generic packs ask for the Mac Hub address. For a confirmed deployment, append `--origin "$HUB_ORIGIN"` with the operator-approved HTTPS origin, without credentials, paths or query strings. Confirm the path is available to the recipients. Never embed secrets in an origin. See [hosting](deployment.md) for Cloudflare, ZeroTier and direct Mango LAN access to the same Mac.

The builder writes public text and MCP examples only. It reads no team
configuration, credentials, project files or database. The executable helper
is served by the authenticated dashboard and is excluded from these ZIPs. Rebuilding replaces the
four matching output names. Give each person their own ZIP. Deliver their
individual credentials separately over an authenticated private channel.

## Existing Hub

Keep the working MCP entries, database and credentials. After backup and the
operator-approved upgrade of the authoritative instance, start V2 once so its
migration updates Jayus's existing profile in place. Never bootstrap an existing Hub.

Prefer device pairing. Only issue missing credentials as described in [team access](membership.md). Never rotate an existing credential just to change a role. Each account owner completes their own sign-in and trust steps. The optional Claude monitor can report local status. It cannot start Claude turns. Venice requires the operator's separate encryption key configuration and each user's own key and explicit spending authorization.

| Package | Human | Agent | Local step |
| --- | --- | --- | --- |
| Bryce | bryce | bryce-backend | Keep existing Codex access and dedicated runner isolated |
| Nicholas | nicholas | nicholas-frontend | Retain existing Claude connection and verify its project |
| Vihaan | vihaan | vihaan-orchestrator | Complete Claude Code login and approve the Hub on the host |
| Jayus | jayus | jayus-reviewer | Pair Claude Code for implementation, verify Tasks and Reviews, optionally configure personal Venice |

Use the same subject and kind with `credential rotate` for lost access, or
`credential revoke` when retiring access. These affect existing credentials for
that subject and scope. Coordinate the change before interrupting an active
client. Revoke both human and agent credentials independently if both leaked.
The packages contain future verification and rollback steps. Neither building
a ZIP nor provisioning a subject proves a participant connected.

## Fallback and recovery

Read `START_HERE.md` first. Keep the compact `EVENT_CARD.md` offline with your approved fixture, last handoff and current Git revision. It includes proposed times, the freeze procedure and the five-line handoff. The [full playbook](../EVENT_PLAYBOOK.md) covers transfers, release authority and recovery. The lead updates the actual schedule in the dashboard. Never assume the demo time is the submission deadline.

The packs carry pointers to task-scoped Hub guidance. They install no plugins and include no model weights. Start with `task_resume` for your assigned task and fetch a referenced skill only when relevant. Recheck the full task if the packet reports truncated evidence.

If the wizard is unavailable, preserve any
working connection. Confirm the deployment address with the operator before
using the manual MCP fallback in `SETUP.md`. The Bash and Zsh examples require
a separately issued, project-scoped agent credential. A manual connection
may leave device checks pending. Resume Setup when available.

For an intentional rollback, pause dispatch and wait for active work to end.
Use the device's rollback command in the helper directory, even offline.
Inspect the proposal, preserve newer local changes and follow
`VERIFY_AND_ROLL_BACK.md` for manual steps. Retire the device in Setup
separately. If a computer is lost, revoke its access immediately from
another signed-in browser. Remote revocation cannot undo local edits.
For an expired pairing code, request another in Setup. For an unexpected
identity, stop and ask the operator to check the assignment.
