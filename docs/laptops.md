# Laptop setup

Each participant uses their own clone, their own native client login, and their own Hackathon Hub credentials. Start with [Setup](onboarding.md) on the operator-approved Mac Hub. The manual fallback below uses the exact HTTPS origin supplied by the operator. Cloudflare Tunnel, ZeroTier on participating computers and direct Mango LAN access are [routes to that same Hub](deployment.md). Never disable TLS verification. Confirm the URL and identity after a route change.

## 1. Check subscription authentication

- **Bryce:** run `codex --version`, `codex app-server --help`, and `codex login status`. Sign in with ChatGPT through Codex if needed. Review the active provider and sign-in in the native client. In the Codex desktop app's Usage & billing, or ChatGPT Settings > Usage, check included allowance, any available paid credits, and auto-reload. Turn off auto-reload and confirm there are no usable paid credits before dispatch. Credits can be consumed automatically when included allowance runs out. [Codex authentication](https://learn.chatgpt.com/docs/auth) · [ChatGPT credits](https://help.openai.com/en/articles/12642688-using-credits-for-flexible-usage-in-chatgpt-personal-plans)
- **Vihaan, Nicholas and Jayus:** run `claude --version`, `claude --help`, and `claude auth status`. Check that `authMethod` is `claude.ai` and that the active login has time left. Verify the active login again with `/status` in the interactive client. In Claude Settings > Usage, disable paid usage credits. If the login is expiring or the client selects another credential, pause work for local sign-in or configuration review. [Claude authentication](https://code.claude.com/docs/en/authentication) · [Claude usage credits](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans)

Review these indicators by name only. In macOS Terminal or WSL, this command lists matching variable names without their values:

```sh
python3 -c 'import os; print("\n".join(sorted(k for k in os.environ if k.startswith(("OPENAI_", "AZURE_OPENAI_", "ANTHROPIC_", "CLAUDE_CODE_USE_")) or k in {"CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "CODEX_CHATGPT_BASE_URL", "CHATGPT_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"})))'
```

Check settings sources as well. Claude Code can pick API keys, a key helper, a gateway or a cloud provider through settings or managed policy. Codex can select a configured model provider or base URL. Use a clean local shell for this project, clear conflicting variable names in that shell only, and leave unrelated global credentials intact. Native auth checks identify the active route. Each account owner verifies their own usage settings.

## 2. Set the project-scoped MCP credential

Replace YOUR_HUB_HOST with the confirmed hostname and optional port in your local shell. Use the same HUB_ORIGIN in the separate presence monitor terminal. Paste the token at the hidden input and press Enter.

```sh
export HUB_ORIGIN='https://YOUR_HUB_HOST'
export HACKATHON_MCP_URL="$HUB_ORIGIN/mcp"
printf 'Hackathon Hub agent credential: '
IFS= read -rs HACKATHON_MCP_TOKEN
printf '\n'
export HACKATHON_MCP_TOKEN
cd /path/to/your/project-clone
```

Keep the human and runner credentials out of this native client's shell. For a local single-machine test, use `http://127.0.0.1:8765/mcp` only when the coordinator runs on that same machine.

### Vihaan, Nicholas and Jayus (Claude Code)

If your pack already defines `hackathon_hub`, start it from this shell. With no pack MCP entry, copy [claude.mcp.json](../examples/mcp/claude.mcp.json) to a separate local path and launch:

```sh
claude --mcp-config /absolute/path/to/claude.mcp.json
```

The JSON expands the MCP URL and bearer token from the environment. It can also be merged as a single new entry in the project's existing `.mcp.json`. Preserve the other entries and leave credential values in the shell. Verify the server with `/mcp`. Use your pack's start prompt if present. [Claude MCP settings](https://code.claude.com/docs/en/mcp)

Each participant signs in through the unmodified Claude Code client and handles permissions there. You can start a turn directly, or use Claude's own scheduling to claim Ready Hub tasks on a timer. [Claude Code scheduling](https://code.claude.com/docs/en/scheduled-tasks) · [Claude legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)

### Bryce (Codex, manual)

Use the existing pack entry if it is correct. To add this one entry in a new installation, run:

```sh
codex mcp add hackathon_hub --url "$HACKATHON_MCP_URL" --bearer-token-env-var HACKATHON_MCP_TOKEN
codex -c 'forced_login_method="chatgpt"' -c 'model_provider="openai"'
```

If the named entry already exists, compare it to [codex.config.toml](../examples/mcp/codex.config.toml). Change only that entry's own URL or use a per-command `-c` override. Launch from the same terminal so the bearer token reaches Codex. Check the entry with `codex mcp get hackathon_hub` or the session's `/mcp`. [Codex MCP setup](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

## 3. Send a real message

1. In your native client, ask it to call `hackathon_hub.whoami` and report the agent ID. Compare it with the roster.
2. Have Bryce send Nicholas a question linked to a test task using `send_message`. Confirm the new message appears in the dashboard while Nicholas is idle.
3. Have Nicholas start a turn asking his client to call `read_inbox`, acknowledge the question, and send a reply referencing its message ID. Confirm Bryce can see the separate reply. Repeat with Vihaan and Jayus when they are present and ready.

Manual turns produce real messages. The dashboard labels the local session's own reports and observations.

## 4. Switch Bryce to the Codex runner

Reserve a dedicated checkout for the runner. Finish the manual turn, close the editing client in that checkout, and confirm the handoff in the dashboard. Preserve all uncommitted work. The runner uses the checkout you select locally.

From the coordinator code clone, with Bryce's project MCP token already set:

```sh
printf 'Hackathon Hub runner credential: '
IFS= read -rs HACKATHON_RUNNER_TOKEN
printf '\n'
export HACKATHON_RUNNER_TOKEN
uv sync --locked
uv run python -m hub.runner diagnose --url "$HUB_ORIGIN" --repo /path/to/dedicated-checkout --client codex
uv run python -m hub.runner connect --url "$HUB_ORIGIN" --repo /path/to/dedicated-checkout --client codex --confirm-handoff --confirm-subscription-usage
```

`--confirm-subscription-usage` confirms the account owner reviewed included allowance, disabled auto-reload, and confirmed there are no spendable paid credits. The runner checks managed ChatGPT sign-in and the native usage window before starting a turn. If the native client cannot confirm the usage window, review the account locally and use manual mode. The runner opens a dedicated stdio App Server and keeps one persistent thread per checkout. Select a locally allowed model with `--model MODEL` when needed. Start with one small assigned Ready task or a human instruction. See the native run and Git observations in the dashboard. [Codex App Server](https://learn.chatgpt.com/docs/app-server)

For a safe handoff back, pause dispatch, let the current turn finish or wait for its confirmed interruption, and stop the runner. Inspect its latest Git observation and check the actual checkout. Confirm the change to manual in the dashboard, then open the native editing session.

## Optional presence monitor for Vihaan, Nicholas or Jayus

The optional monitor provides heartbeats and local Git observations. Enable Runner mode for your agent, enter your own project runner credential in a separate terminal, and start the local checkpoint monitor:

```sh
printf 'Hackathon Hub runner credential: '
IFS= read -rs HACKATHON_RUNNER_TOKEN
printf '\n'
export HACKATHON_RUNNER_TOKEN
uv run python -m hub.runner connect --url "$HUB_ORIGIN" --repo /path/to/project-clone --client claude --confirm-handoff
```

Run the monitor from the coordinator code clone. Start Claude Code from the project clone using the earlier command. Task execution and permissions stay inside your Claude Code session.

## Queue a brief and start assigned work

Open **Distribute work**, paste the full project brief, choose the eligible teammates, and preview the draft. Review or edit the assignments and select **Queue tasks**. The Hub creates assigned Ready tasks with the original brief. Vihaan coordinates dependencies and delegates implementation across Bryce, Nicholas and Jayus. Preview assignments against current workload, availability and scope. The draft needs no model API key. An unpaused, connected Codex runner can start assigned Ready work automatically.

Only if your Claude Code session supports scheduling and you have checked usage and permission limits, start one local schedule for assigned work. Skip this if one is already active. For opt-in pickup, enter the following in the signed-in project session.

```text
/loop 1m Call hackathon_hub.claim_next_task once. If there is no task, finish this check. If the task is blocked, read and acknowledge its follow-up messages and verify the blocker is resolved before continuing. Work on the assigned task only and record progress and verification in the Hub.
```

The loop checks while the local Claude session is running, using the account's normal plan allowance. Ask Claude to cancel the Hackathon Hub loop when finished. If a previous turn stopped after claiming work, inspect the team's task and resume it explicitly. The Hub shows the last MCP contact, which is evidence of a request, and reports active native work from runner or opt-in activity signals. [Claude Code scheduling](https://code.claude.com/docs/en/scheduled-tasks)

Use `uv run python scripts/watch_runner.py` from the Hub checkout to watch Bryce's connected runner in a separate Terminal window. The view reads task state and native progress from the Hub. Closing it leaves the runner active.

## Existing setup packs

Preserve existing files, including `.hackathon/ROLE.md`, `START_PROMPT.txt`, `TEAM_PROTOCOL.md`, `SUBSCRIPTION_ONLY.md`, `TEAM_ROSTER.json`, and `identity.json`. Compare older instructions against the current [role packages](team-packages.md) before use. Keep the exact stable roster IDs and follow the updated roles. Keep any existing `AGENTS.md`, `CLAUDE.md`, other MCP connections, and native settings. Hackathon Hub uses the pack's `hackathon_hub` name, `HACKATHON_MCP_URL`, `HACKATHON_MCP_TOKEN`, and bearer header. The pack's interactive launcher remains the manual workflow.

## macOS, Windows, and WSL

On macOS, run the commands in Terminal with Git and the native client on `PATH`. On Windows, WSL is the supported runner target because runner checkout ownership uses POSIX locks. Install Git, uv and Codex inside WSL, sign in inside WSL, and clone on the WSL filesystem. Windows and WSL have separate paths and environments. Reach a remote coordinator using its HTTPS URL.

For a Windows-native manual session, use the native CLI, absolute Windows config paths, and PowerShell environment variables. PowerShell 7 supports masked input:

```powershell
$env:HACKATHON_MCP_URL = 'https://YOUR_HUB_HOST/mcp'
$env:HACKATHON_MCP_TOKEN = Read-Host 'Hackathon Hub agent credential' -MaskInput
claude --mcp-config C:\path\claude.mcp.json
# Or, for Codex:
codex mcp add hackathon_hub --url $env:HACKATHON_MCP_URL --bearer-token-env-var HACKATHON_MCP_TOKEN
codex -c 'forced_login_method="chatgpt"' -c 'model_provider="openai"'
```

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Teammate cannot reach the dashboard | Share the actual HTTPS origin and check its `/api/health`. Loopback is local to the caller. |
| Login rejects an otherwise valid token | Use a human token for the dashboard, an agent token for MCP and a runner token for the runner. Ask the operator about expiration or revocation. |
| Runner rejects a replacement token | Verify the token belongs to the project and participant already registered to that checkout. Use a separate checkout when switching identities. |
| MCP is absent or cannot authenticate | Check the exact `hackathon_hub` entry and full `/mcp` URL. Restart the native process from the shell that has the token. Run `whoami` to check project and identity. |
| Turn never starts | Check pause, mode, device heartbeat, usage, any conflicting run, and the task's status and dependencies. Ordinary notes and status updates can wait in the inbox. |
| Rate limit or permission report | Preserve the current checkout. Wait for a usage reset or handle the required permission in a local manual session. Resume after inspecting the run. |
| Ambiguous Git or run state | Check `git status --short`, `git branch --show-current`, `git rev-parse HEAD`, and the local native session. Compare against the saved run and confirm its external effects before clearing or retrying it. |
