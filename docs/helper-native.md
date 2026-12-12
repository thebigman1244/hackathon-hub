# Native sessions from Setup

Use the helper command for your own device in Setup. Run `--check` from a trusted terminal, use `--repair` to approve the project and the launch preference, then use `--launch`. Keep the Hub origin and device ID from the dashboard in each command. Close any previously opened session before switching projects. The helper starts a new interactive session in the verified checkout. It cannot reconfigure an already open client or a browser-only session.

## Sign in

- Bryce runs `codex login`, chooses ChatGPT, then confirms `codex login status` reports ChatGPT.
- Nicholas, Vihaan and Jayus each run `claude auth login` on their own machine and select their Claude subscription. Check `claude auth status` locally for a signed-in `claude.ai` account. Do not share the output.
- If the CLI reports an unknown method or the shell contains provider overrides, review the CLI version, configured provider, organization policy and shell variables. Open a clean terminal for this project and recheck. Leave other projects' credentials intact.
- The helper checks the native login method. Only the account holder can verify remaining allowance, plan limits and extra usage settings. Check these before sending a prompt. No test inference runs during diagnosis.

## What changes

Repair saves a fingerprint of the approved session configuration in the paired device record. It covers the member, project, workspace and generated client arguments. Changing those inputs requires fresh approval. No native login file, global MCP configuration or project MCP file is rewritten. Rollback forgets the launch preference. Close active sessions and revoke the device in Setup to invalidate its Hub access.

Codex checks the existing server list and inspects the effective `hackathon_hub` entry with `codex mcp get hackathon_hub --json` under launch overrides. A disabled entry, incompatible transport, custom headers or tool filters block the launch. Review conflicts locally and keep any unrelated settings. The session sets the Hub URL, bearer variable, ChatGPT login method and OpenAI provider through command-line configuration.

Claude Code checks availability of `--strict-mcp-config` and `--mcp-config`. The session loads the generated HTTP entry separately to avoid duplicate or shadowed registrations. Other servers remain available on normal launches. Managed restrictions still apply. Inspect the actual server status in the new session.

The bearer value goes into a process environment variable. Arguments contain only its name or placeholder. Native tools, plugins, hooks and subprocesses may inherit the environment. Use only trusted projects and settings. Never print the variable, paste environment dumps into chat or enable debug logging for this step.

## Verify activation

The helper negotiates Streamable HTTP at the paired origin's `/mcp` endpoint, checks required tools and calls `whoami`. It compares the returned agent, project and client against the paired profile. A mismatch blocks launch. Revoke the incorrect device and pair again under the intended account.

After launch, inspect `/status` for the subscription account and `/mcp` for `hackathon_hub`. If approval is required, review the endpoint and requested permissions. Ask the client to call `whoami`, compare the result with Setup, then ask it to call `setup_verify` with the device ID shown in Setup. This native turn can consume subscription allowance. Refresh Setup to see the recorded activation. The helper never calls the activation tool itself.

Consult the [Codex CLI reference](https://learn.chatgpt.com/docs/developer-commands?surface=cli), [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference), [Claude Code MCP configuration](https://code.claude.com/docs/en/mcp) and [MCP lifecycle](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle).
