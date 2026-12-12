"""Native subscription checks and device-bound, launch-only MCP configuration."""

import hashlib
import json
import os
import re

if __package__:
    from .runtime import SetupError
else:
    from runtime import SetupError

SERVER = "hackathon_hub"
PROTOCOL = "2025-06-18"
TOKEN_ENV = "HUB_PAIRED_MCP_TOKEN"


def _client(ctx):
    status, output = ctx.run(ctx.client, "--version")
    version = re.search(r"\b\d+\.\d+\.\d+\b", output)
    if status or not version:
        missing = status == 127
        ctx.mark(
            "client",
            "missing" if missing else "unavailable",
            code="cli_missing" if missing else "cli_unreadable",
        )
        ctx.mark("subscription", "unavailable", code="cli_missing")
        print(
            f"Install or update the official {ctx.client} CLI and check {ctx.client} --version in this terminal."
        )
        return False
    ctx.mark("client", "verified", version.group())
    codex = ctx.client == "codex"
    prefixes = ("OPENAI_", "AZURE_OPENAI_") if codex else ("ANTHROPIC_", "CLAUDE_CODE_USE_")
    overrides = (
        {"CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "CODEX_CHATGPT_BASE_URL", "CHATGPT_BASE_URL"}
        if codex
        else {"CLAUDE_CODE_OAUTH_TOKEN"}
    )
    if any(
        value and (key.upper().startswith(prefixes) or key.upper() in overrides)
        for key, value in os.environ.items()
    ):
        ctx.mark("subscription", "manual", code="provider_override")
        print(
            "A provider override is set. Open a clean terminal without model keys or gateway overrides, then recheck."
        )
        return False
    if codex:
        status, output = ctx.run("codex", "login", "status", cwd=ctx.workspace)
        native = re.search(r"(?im)^logged in (?:using|with) chatgpt\s*$", output)
        guidance = "Run codex login, choose ChatGPT and confirm codex login status reports ChatGPT."
    else:
        status, output = ctx.run("claude", "auth", "status", cwd=ctx.workspace)
        try:
            auth = json.loads(output)
        except ValueError:
            auth = None
        native = (
            isinstance(auth, dict)
            and auth.get("loggedIn") is True
            and auth.get("authMethod") == "claude.ai"
            and auth.get("apiProvider", "firstParty") == "firstParty"
            and not auth.get("apiKeySource")
        )
        guidance = (
            "Run claude auth login, choose your Claude subscription and check /status in Claude Code."
        )
    if status or not native:
        ctx.mark("subscription", "manual", code="verify_login")
        print(guidance, "Recheck with --check. Never paste credentials here.")
        return False
    ctx.mark("subscription", "verified")
    return True


def _request(ctx, method, number, **params):
    result = ctx.rpc({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
    if (
        result.get("jsonrpc") != "2.0"
        or result.get("id") != number
        or "error" in result
        or not isinstance(result.get("result"), dict)
    ):
        raise ValueError
    return result["result"]


def _verify(ctx):
    if not ctx.mcp_token:
        ctx.mark("mcp", "missing", code="device_token_required")
        print("Run --repair to provision this device's Hub credential.")
        return False
    try:
        hello = _request(
            ctx,
            "initialize",
            1,
            protocolVersion=PROTOCOL,
            capabilities={},
            clientInfo={"name": "hub-setup", "version": "1.0.0"},
        )
        if (
            hello.get("protocolVersion") != PROTOCOL
            or hello["serverInfo"]["name"] != SERVER
            or not isinstance(hello["capabilities"]["tools"], dict)
        ):
            raise ValueError
        ctx.rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
        required = {"whoami", "setup_verify", *ctx.tools}
        params = {}
        for page in range(8):
            result = _request(ctx, "tools/list", 2 + page, **params)
            for tool in result["tools"]:
                required.discard(tool["name"])
            cursor = result.get("nextCursor")
            if not required or not cursor:
                break
            if not isinstance(cursor, str) or len(cursor) > 2048:
                raise ValueError
            params = {"cursor": cursor}
        if required:
            ctx.mark("mcp", "failed", code="mcp_tools")
            print("Required tools are missing. Confirm the Hub and helper versions match.")
            return False
        identity = _request(ctx, "tools/call", 10, name="whoami", arguments={})
        member = identity.get("structuredContent")
        expected = {
            "id": ctx.agent,
            "agent_id": ctx.agent,
            "project_id": ctx.project,
            "client": ctx.client,
        }
        if (
            identity.get("isError")
            or not isinstance(member, dict)
            or any(member.get(k) != v for k, v in expected.items())
        ):
            ctx.mark("mcp", "failed", code="identity_mismatch")
            print(
                "The authenticated member, project or client did not match. Review your device pairing before continuing."
            )
            return False
    except SetupError as exc:
        ctx.mark("mcp", "failed", code="mcp_unreachable")
        print(str(exc))
        return False
    except (ValueError, KeyError, TypeError):
        ctx.mark("mcp", "failed", code="mcp_protocol")
        print("MCP negotiation failed. Confirm the Hub supports authenticated Streamable HTTP at /mcp.")
        return False
    ctx.mark("mcp", "verified")
    return True


def _args(ctx):
    endpoint = ctx.hub + "/mcp"
    if ctx.client == "claude":
        config = {
            "type": "http",
            "url": endpoint,
            "headers": {"Authorization": "Bearer ${" + TOKEN_ENV + "}"},
        }
        return (
            "claude",
            "--strict-mcp-config",
            "--mcp-config",
            json.dumps({"mcpServers": {SERVER: config}}),
        )
    return (
        "codex",
        "-c",
        'forced_login_method="chatgpt"',
        "-c",
        'model_provider="openai"',
        "-c",
        f"mcp_servers.{SERVER}.url={json.dumps(endpoint)}",
        "-c",
        f'mcp_servers.{SERVER}.bearer_token_env_var="{TOKEN_ENV}"',
    )


def _codex_config(ctx, overlay=False):
    """CLI overrides merge into existing TOML. Refuse incompatible or disabled entries."""
    prefix = _args(ctx) if overlay else ("codex",)
    command = ("get", SERVER) if overlay else ("list",)
    status, output = ctx.run(*prefix, "mcp", *command, "--json", cwd=ctx.workspace)
    if status:
        return False
    try:
        entries = [json.loads(output)] if overlay else json.loads(output)
        if not isinstance(entries, list) or any(
            not isinstance(e, dict) or not e.get("name") for e in entries
        ):
            return False
        if any(TOKEN_ENV in json.dumps(e) for e in entries if e["name"] != SERVER):
            return False
        matches = [e for e in entries if e["name"] == SERVER]
        if not matches:
            return not overlay
        (entry,) = matches
        transport = entry["transport"]
        if (
            entry.get("enabled") is not True
            or entry.get("disabled_reason")
            or entry.get("disabled_tools")
            or entry.get("enabled_tools") is not None
            or transport.get("type") != "streamable_http"
            or transport.get("http_headers")
            or transport.get("env_http_headers")
            or transport.get("http_headers_helper")
        ):
            return False
        return not overlay or (
            transport.get("url") == ctx.hub + "/mcp"
            and transport.get("bearer_token_env_var") == TOKEN_ENV
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _registration(ctx):
    if ctx.client == "codex":
        compatible = _codex_config(ctx) and _codex_config(ctx, overlay=True)
        preview = "Override only the Hub URL and token variable in this Codex session. Use the ChatGPT login and OpenAI provider."
    else:
        status, help_text = ctx.run("claude", "--help", cwd=ctx.workspace)
        compatible = not status and "--strict-mcp-config" in help_text and "--mcp-config" in help_text
        preview = "Load only the paired Hub MCP server for this Claude Code session. Other MCP servers stay configured for normal launches."
    if not compatible:
        ctx.mark("registration", "failed", code="registration_conflict")
        print(
            "Update the CLI. Review conflicting commands, disabled servers, tool filters or custom headers for hackathon_hub. No native file was changed."
        )
        return False
    scope = json.dumps([ctx.agent, ctx.project, str(ctx.workspace), *_args(ctx)])
    fingerprint = hashlib.sha256(scope.encode()).hexdigest()
    if ctx.history.get("mcp") != fingerprint:
        if ctx.mode != "repair" or not ctx.confirm(
            f"Save a launch preference for {SERVER} at {ctx.hub}/mcp? {preview} "
            "No native files will change. Only launch with trusted settings, plugins and hooks."
        ):
            ctx.mark("registration", "missing", code="registration_required")
            print("Use --repair to approve the session configuration.")
            return False
        ctx.history["mcp"] = fingerprint
    ctx.mark("registration", "configured")
    return True


def inspect_native(ctx):
    if ctx.mode == "rollback":
        if "mcp" in ctx.history and ctx.confirm(
            "Forget this device's launch preference? Close any already launched session separately."
        ):
            del ctx.history["mcp"]
        return False
    authenticated = _client(ctx)
    connected = _verify(ctx)
    if not ctx.workspace or not authenticated or not connected:
        code = (
            "workspace_required"
            if not ctx.workspace
            else "verify_login"
            if not authenticated
            else "device_token_required"
        )
        ctx.mark("registration", "unavailable", code=code)
        return False
    return _registration(ctx)


def launch(ctx):
    """Caller must require a successful inspect_native in this same invocation."""
    if ctx.mode != "launch" or not ctx.workspace or not ctx.mcp_token:
        raise SetupError("Complete setup checks before launching.")
    print(
        "Check /status and /mcp in the new session. Ask the client to call hackathon_hub whoami and setup_verify for this device."
    )
    return ctx.launch(*_args(ctx), extra_env={TOKEN_ENV: ctx.mcp_token})
