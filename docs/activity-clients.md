# Share native client activity

1. Sign in to the project's Hub dashboard and open **Activity & Usage**. Issue an Activity credential for your agent and download the launcher.
2. Open a terminal in the repository where you do the team's work. Use Python 3.11 or newer and a current native client already signed in to your own subscription.
3. Launch the client using the dashboard URL and the downloaded script. Enter the Activity credential at the hidden prompt.

```sh
python3 ~/Downloads/activity_client.py codex --hub https://your-dashboard.example
python3 ~/Downloads/activity_client.py claude --hub https://your-dashboard.example
```

If you have the Hackathon Hub source checkout, you can run the same launcher with `uv run --locked python -m hub.activity_client` in that checkout. When working on a separate project, run the downloaded script from that project's repository. Add `--resume` to continue the native client's latest local session in that checkout.

The launcher opens the normal interactive CLI and keeps its login, MCP configuration, and permissions. Settings only apply to the launched process. Close the CLI to stop sharing from that process. Revoke the Activity credential in the dashboard to stop it accepting further reports for that agent.

The launcher receives official OpenTelemetry JSON over a temporary loopback address and sends only time, activity category, tool category, duration and token counts when available. The Hub records usage received during opted-in sessions. It cannot read earlier sessions or your account's full subscription usage. Sessions started outside the launcher, including Codex Desktop and Claude Code web sessions, still show their normal Hub messages, tasks and handoffs.

Codex uses per-request input, output, cache, reasoning and total counters when exported. Claude uses the per-request API event and includes reported cache reads and writes in input. Its event does not expose a separate reasoning-token count. Cache reads and writes are subsets of input. These reports measure native client consumption. Jev usage remains available in Saver.

Claude's session-level Stop hook marks a completed turn. Codex uses the reported end of a native turn to mark it finished and measure its elapsed time. The finished event records when the turn stopped, which includes failures and interruptions. Some versions or account configurations omit certain events. A missing value means the launcher has no provider count for that field.

Provider references are [Codex telemetry configuration](https://learn.chatgpt.com/docs/config-file/config-reference), [Codex telemetry instrumentation](https://github.com/openai/codex/blob/main/codex-rs/otel/README.md), and [Claude Code monitoring](https://code.claude.com/docs/en/monitoring-usage).
