"""Interactive, one-shot checks and explicitly approved local repairs."""

import argparse
import copy
import getpass
import os
import platform
import re
import subprocess
import sys
import warnings
from datetime import datetime, timezone

import native
from runtime import (
    CredentialRejected,
    SetupError,
    environment,
    executable,
    load,
    local_path,
    origin,
    run,
    save,
    send,
    unchanged,
    yes,
)
from workspace import optional, rollback_skills, workspace

CLIENTS = {
    "bryce-backend": "codex",
    "nicholas-frontend": "claude",
    "vihaan-orchestrator": "claude",
    "jayus-reviewer": "claude",
}
PREFIX = "/api/setup/helper/"


def validate(hub, profile, device, prior):
    if (
        not re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}", device)
        or profile["device_id"] != device
        or profile["mcp_url"] != hub + "/mcp"
        or profile["agent_id"] not in CLIENTS
        or CLIENTS[profile["agent_id"]] != profile["client"]
        or (
            prior
            and any(
                profile[k] != prior[k]
                for k in ("device_id", "client", "agent_id", "project_id", "mcp_url")
            )
        )
    ):
        raise SetupError("Device, project, member or MCP origin mismatch. Review Setup and pair again.")


def system():
    name = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}.get(platform.system())
    if not name:
        raise SetupError("Use macOS, Linux, WSL or Windows.")
    if name == "linux" and "microsoft" in platform.release().lower():
        name = "wsl"
    arch = platform.machine().lower()
    return name, {"arm64": "arm64", "aarch64": "arm64", "amd64": "x86_64", "x86_64": "x86_64"}.get(
        arch, "other"
    )


class Context:
    run = staticmethod(run)

    def __init__(self, hub, record, mode, path, previous):
        self.hub = hub
        self.record = record
        self.path = path
        self.previous = previous
        self.mode = mode
        self.profile = p = record["profile"]
        self.agent = p["agent_id"]
        self.client = p["client"]
        self.project = p["project_id"]
        self.tools = p["tools"]
        self.history = record["history"]
        self.workspace = None
        self.directory = ""
        self.mcp_token = record.get("agent_token")
        self.checks = {}
        self.mcp_rejected = False

    def confirm(self, description):
        return self.mode in ("repair", "rollback") and yes(description)

    def commit(self):
        if self.record != self.previous:
            save(self.path, self.record, self.previous)
            self.previous = copy.deepcopy(self.record)

    def rpc(self, payload):
        try:
            return send(
                self.hub,
                "/mcp",
                self.mcp_token,
                payload,
                None if payload["method"] == "initialize" else native.PROTOCOL,
            )
        except CredentialRejected:
            self.mcp_rejected = True
            raise SetupError(
                "Device MCP credential rejected. Use Repair to request a replacement."
            ) from None

    def post(self, route, body=None):
        return send(self.hub, PREFIX + route, self.record["token"], body or {})

    def launch(self, *args, extra_env=None):
        if args[0] != self.client or not self.workspace or self.mode != "launch":
            raise SetupError("Check the selected workspace and native client first.")
        if not yes(
            f"Start {self.client} in {str(self.workspace)!r} with this device's MCP credential? Trusted plugins and subprocesses may inherit it. Native turns can use subscription allowance."
        ):
            return 1
        binary = executable(self.client)
        if not binary:
            raise SetupError("Reinstall the native CLI before launch.")
        return subprocess.run(
            [binary, *args[1:]], cwd=self.workspace, env=environment(extra_env)
        ).returncode

    def mark(self, name, status, version="", code=""):
        item = {"status": status}
        if version and re.fullmatch(r"[a-zA-Z0-9_.+-]{1,64}", version):
            item["version"] = version
        if code and re.fullmatch(r"[a-z0-9_]{1,48}", code):
            item["code"] = code
        self.checks[name] = item
        print(name, *item.values())

    def provision(self):
        if self.mcp_token:
            if datetime.fromisoformat(self.record["expires_at"]) > datetime.now(timezone.utc):
                return
            self.mcp_token = None
        if self.confirm(
            "Issue a project MCP credential for this device and store it in the private setup record? This replaces any prior MCP credential for this pairing only."
        ):
            result = self.post("provision")
            self.mcp_token = result["agent_token"]
            self.record.update(agent_token=self.mcp_token, expires_at=result["expires_at"])
            self.commit()

    def rollback(self):
        print(
            "Close paired sessions first. Checkouts, untracked work, native sign-ins and manual registrations are preserved."
        )
        rollback_skills(self)
        native.inspect_native(self)
        self.commit()
        if not self.confirm(
            f"Revoke this Hub device and erase only {str(self.path)!r}, including credentials and any remaining rollback history?"
        ):
            return 1
        try:
            if self.post("revoke").get("revoked") is not True:
                raise SetupError("Revocation failed.")
        except SetupError:
            print("Revocation could not be confirmed. Revoke this device from Setup when online.")
        with unchanged(self.path, self.previous):
            self.path.unlink()
        return 0


def connect(hub, device, mode):
    if device:
        path = local_path(hub, device)
        previous = load(path)
        if not previous:
            raise SetupError(
                "No matching device on this computer. Confirm the Hub address or pair again."
            )
        record = copy.deepcopy(previous)
        if mode != "rollback":
            record["profile"] = send(hub, PREFIX + "profile", record["token"], {})
    else:
        if not yes(
            f"Pair with {hub!r}? This consumes a one-time code and stores device credentials in your private ~/.hackathon-hub-setup folder."
        ):
            return None
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            code = getpass.getpass("One-time pairing code (hidden): ").strip()
        if not code.startswith("hhub_pair_"):
            raise SetupError("Use a one-time code from Setup.")
        result = send(hub, PREFIX + "pair", data={"code": code})
        device = result["profile"]["device_id"]
        path = local_path(hub, device)
        previous = load(path)
        if previous and not yes(
            "Replace this pairing's local credentials and preserve its rollback history?"
        ):
            print("Pairing was consumed. Revoke or re-pair this device from Setup.")
            return None
        record = {
            "token": result["token"],
            "profile": result["profile"],
            "history": (previous or {}).get("history", {}),
            "directory": (previous or {}).get("directory", ""),
        }
    if not record["token"].startswith("hhub_device_"):
        raise SetupError("Invalid pairing. Request another code.")
    validate(hub, record["profile"], device, previous and previous["profile"])
    ctx = Context(hub, record, mode, path, previous)
    print(
        f"Hub {hub!r} • member {ctx.agent} • project {ctx.project!r} • client {ctx.client} • device {device}"
    )
    if not previous or previous["token"] != record["token"]:
        ctx.commit()
        print(
            f"Paired. For future runs add --device {device} and --check, --repair, --launch or --rollback."
        )
    return ctx


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(
            2,
            "Invalid options. Provide only the Hub origin and, for paired devices, a device ID and one action. Enter codes only at the hidden prompt.\n",
        )


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--hub", required=True, help="Exact HTTPS Hub origin")
    parser.add_argument("--device", help="Device ID from Setup. Omit for initial pairing.")
    selection = parser.add_mutually_exclusive_group()
    for name in ("check", "repair", "launch", "rollback"):
        selection.add_argument("--" + name, dest="mode", action="store_const", const=name)
    args = parser.parse_args()
    if bool(args.device) != bool(args.mode):
        parser.error("Supply both device and action, or neither for initial pairing.")
    if sys.version_info < (3, 12):
        raise SetupError("Install Python 3.12+ from python.org and retry.")
    if not sys.stdin.isatty():
        raise SetupError("Run in an interactive terminal with hidden password entry.")
    os.umask(0o077)
    system_name, arch = system()
    ctx = connect(origin(args.hub), args.device, args.mode or "repair")
    if not ctx:
        return 1
    if ctx.mode == "rollback":
        return ctx.rollback()
    if not yes(
        "Confirm this member and project. Run local version, login, Git, selected skill and MCP checks and report status codes, versions, OS, architecture and your approved workspace path?"
    ):
        return 1
    ctx.mark("python", "verified", platform.python_version())
    try:
        workspace(ctx, ctx.record)
    except (SetupError, OSError, RuntimeError):
        ctx.mark("repository", "failed", code="select_workspace")
        print("Check the absolute local path and permissions.")
    if ctx.directory:
        ctx.record["directory"] = ctx.directory
    ctx.provision()
    ready = native.inspect_native(ctx)
    if ctx.mcp_rejected and ctx.mode == "repair":
        ctx.mcp_token = None
        ctx.provision()
        if ctx.mcp_token:
            ready = native.inspect_native(ctx)
    ctx.commit()
    try:
        optional(ctx)
    except (OSError, RuntimeError, SetupError):
        print("Optional installation could not be checked. Verify paths and permissions in Setup.")
        for key in ("saver", "rtk", "graphify", "node", "ponytail"):
            if key in ctx.profile["options"] and key not in ctx.checks:
                ctx.mark(key, "manual", code="installation_unverified")
    ctx.commit()
    response = ctx.post(
        "report",
        dict(
            version=ctx.profile["version"],
            os=system_name,
            arch=arch,
            workspace=ctx.directory,
            checks=ctx.checks,
        ),
    )
    if response.get("accepted") is not True:
        raise SetupError("Report rejected. Refresh Setup and recheck.")
    print("Report accepted. Check Setup for remaining actions.")
    if ready:
        print(
            f"Launch with --device {ctx.profile['device_id']} --launch and ask the native client to call setup_verify with that device ID."
        )
        if ctx.mode == "launch":
            return native.launch(ctx)
    return 0 if ready else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SetupError as exc:
        sys.exit(str(exc))
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        sys.exit("Stopped. Use an interactive terminal and review partial changes in Setup.")
    except Exception:
        sys.exit(
            "Setup interrupted. Check local permissions, helper version and device details in Setup, then retry."
        )
