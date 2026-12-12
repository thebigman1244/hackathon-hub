# Saver setup for native clients

The saver uses the existing `hackathon_hub` MCP connection in a normal interactive Codex or Claude Code session. Keep your existing project and agent credentials. The Mac companion handles Jev authentication. [Laptop setup](laptops.md)

| Person | Native client | Verify with `hackathon_hub.whoami` |
| --- | --- | --- |
| Bryce | Codex | `bryce-backend` |
| Nicholas | Claude Code | `nicholas-frontend` |
| Vihaan | Claude Code or Remote Control of his local session | `vihaan-orchestrator` |

## Install the project saver skill

In the Hub checkout, run the following with the absolute path to your **hackathon project clone**. Set `--client codex` for Bryce or `--client claude` for Nicholas and Vihaan. The command writes only the skill in the selected clone and preserves a conflicting copy.

```sh
python3 scripts/setup_saver_guidance.py install-skill --client codex --project /path/to/hackathon-clone
```

Start a new native session from the project clone using your existing setup. In Codex, select `$hackathon-hub-saver`. In Claude, run `/hackathon-hub-saver`. To verify the saver without incurring a provider call, ask the agent to check `extension_status` and request `saver_context` for a real task ID. Verify the task scope, cited versions, and completeness flag. Source expansion and context reads are available independently of Ponytail. [Codex project skills](https://developers.openai.com/api/reference/cli) · [Claude Code skills](https://code.claude.com/docs/en/skills)

To remove the skill, run the same command with `remove-skill` in place of `install-skill`. The helper removes an exact shipped copy and preserves local edits.

## Prepare optional Ponytail guidance

From the Hub checkout, run the preparation command. It fetches upstream **5.3.3** at `14f133a35df6c6e629faaec19135c0aa79d05665` and prepares a local native plugin directory under `data/ponytail`. It carries upstream’s MIT notice. The Codex marketplace points to that local snapshot. The Claude manifest loads the upstream guidance hooks and leaves out Ponytail’s optional Band ledger and webhook module. [Reviewed Ponytail source](https://github.com/DietrichGebert/ponytail/tree/14f133a35df6c6e629faaec19135c0aa79d05665)

```sh
python3 scripts/setup_saver_guidance.py prepare-ponytail
```

Before activating, make sure Node is on the native hook’s `PATH`. If you already installed Ponytail by another route, use one copy after checking its revision and configuration. Start with `PONYTAIL_DEFAULT_MODE=lite`. Set `PONYTAIL_MAP=0` in the shell you use to launch the native client to keep the optional workspace map out of the prompt. Leave existing role instructions and statusline settings intact.

### Bryce · Codex

Run from the Hub checkout. These commands register and install the prepared plugin in your native Codex profile.

```sh
codex plugin marketplace add "$PWD/data/ponytail"
codex plugin add ponytail@hackathon-hub-ponytail
codex plugin list --marketplace hackathon-hub-ponytail
```

From the hackathon project clone, start your working Codex login with `PONYTAIL_DEFAULT_MODE=lite PONYTAIL_MAP=0` set in that Terminal. Open `/hooks`, review the Ponytail lifecycle entries, and explicitly trust the ones you want to run. Start a new thread. On desktop, restart before checking the hooks. In the new thread, look for the Ponytail hook context reporting `lite`. These steps preserve the existing Hackathon Hub bearer environment reference. [Codex plugin setup](https://developers.openai.com/plugins/build/plugins) · [Upstream Codex steps](https://github.com/DietrichGebert/ponytail/blob/14f133a35df6c6e629faaec19135c0aa79d05665/INSTALL.md#codex)

### Nicholas and Vihaan · Claude Code

From the hackathon project clone, use your existing Claude CLI launch command and append `--plugin-dir /absolute/path/to/hackathon-hub/data/ponytail/ponytail`. Start it with `PONYTAIL_DEFAULT_MODE=lite PONYTAIL_MAP=0`, as in this example when your MCP connection is already in the native config:

```sh
PONYTAIL_DEFAULT_MODE=lite PONYTAIL_MAP=0 claude \
  --plugin-dir /absolute/path/to/hackathon-hub/data/ponytail/ponytail
```

Keep any existing `--mcp-config` argument if you use one. Review the native trust prompt, open `/hooks`, and check the SessionStart output or run `/ponytail:ponytail lite` in the active thread. Decline the optional Ponytail statusline setup to preserve your statusline. Vihaan can configure this in his home Terminal and use `/remote-control` to open the same local session in his browser. [Claude plugin loading](https://code.claude.com/docs/en/plugins/create-marketplace) · [Remote Control](https://code.claude.com/docs/en/remote-control)

### Mode, verification, and rollback

The reviewed hooks support Off, Lite, Full, and Ultra. A native mode confirmation applies to the session you observed. The Hub may show the requested mode while the effective mode stays **Unverified**. A local `.ponytail-active` flag can be shared by sessions and is insufficient evidence of a specific thread’s mode. Keep a benchmark’s Ponytail-off arms in fresh sessions without the plugin loaded. [Pinned hook runtime](https://github.com/DietrichGebert/ponytail/blob/14f133a35df6c6e629faaec19135c0aa79d05665/hooks/ponytail-runtime.js)

For Codex rollback, run `codex plugin remove ponytail@hackathon-hub-ponytail` and then `codex plugin marketplace remove hackathon-hub-ponytail`. In Claude, close the session and omit `--plugin-dir` next time. The upstream hooks may leave their own mode marker and a copy of the optional statusline script. Those files are inert with the plugin absent and its statusline unselected. Keep any files from an earlier Ponytail install. Existing MCP, authentication, and role pack entries remain usable through the normal native launch.
