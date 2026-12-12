"""Versioned requirements. Fingerprints track independent evidence rather than tutorial clicks."""

import hashlib
import json
from datetime import timedelta

from .skills import REGISTRY
from .store import after

VERSION = "1.2"
ROLES = {
    "bryce-backend": (
        "codex",
        "Start with integration, APIs and deployment. Own an independent feature where useful. Confirm the release owner before merging.",
        ("venice", "saver", "graphify", "rtk", "ponytail", "ecc", "caveman"),
    ),
    "nicholas-frontend": (
        "claude",
        "Start with the user journey, accessibility and responsive behavior. Take a full feature when its interface and test fixtures are ready.",
        ("saver", "ecc", "graphify", "ponytail", "rtk"),
    ),
    "vihaan-orchestrator": (
        "claude",
        "Set the demo objective, scope and freeze. Confirm release ownership and assign work by dependencies, edit paths and reported capacity.",
        ("ecc", "caveman", "saver", "graphify", "ponytail"),
    ),
    "jayus-reviewer": (
        "claude",
        "Implement complex changes, debug failures and review architecture and code. "
        "Use task branches and regression checks. Coordinate releases when designated. Have another engineer review and authorize your own changes.",
        ("ecc", "saver", "ponytail", "rtk", "graphify", "venice", "caveman"),
    ),
}
TOOLS = [
    "whoami",
    "get_project_state",
    "list_tasks",
    "read_inbox",
    "inbox_since",
    "send_message",
    "file_list",
    "file_download",
    "file_upload",
    "file_share",
    "memory_search",
    "memory_read",
    "request_review",
    "list_reviews",
    "setup_verify",
]


def discovery_tools(aid):
    if aid != "jayus-reviewer":
        return TOOLS
    return [
        *TOOLS,
        "claim_task",
        "update_task",
        "get_review",
        "graph_query",
        "saver_context",
        "saver_decide",
        "extension_status",
        "skill_guidance",
    ]


# Increment only a changed requirement's revision. Native checks belong to the helper.
RULES = {
    "collaboration": (
        1,
        "Hub collaboration",
        "Check identity, project and tools, then exercise delivery, tasks, files, memory and review permissions in isolation.",
        "Run the Hub checks. If they fail, inspect Diagnostics and sign in again with your own account.",
    ),
    "python": (
        1,
        "Python 3.12+",
        "Runs the setup helper locally.",
        "Install Python 3.12 or later from python.org, reopen your terminal and run the helper.",
    ),
    "git": (
        1,
        "Git",
        "Needed for your own working copy and branches.",
        "Install Git from git-scm.com/install for this operating system and reopen the terminal.",
    ),
    "repository": (
        1,
        "Project checkout",
        "Match the project’s GitHub origin and preserve local edits.",
        "Choose a matching clone or an unused directory. Sign in to GitHub locally and approve cloning in Repair.",
    ),
    "client": (
        1,
        "Native client",
        "Your own local coding CLI runs on your subscription.",
        "Follow the official client installer, then reopen your terminal and check again.",
    ),
    "subscription": (
        1,
        "Subscription sign-in",
        "Checks native login status without reading account tokens.",
        "Sign in inside your native client using your subscription. Remove billing overrides from this launch environment and recheck.",
    ),
    "registration": (
        1,
        "MCP configuration",
        "Use hackathon_hub over Streamable HTTP in your intended workspace.",
        "Use Repair to provision scoped access. Resolve any existing registration conflict locally before rechecking.",
    ),
    "mcp": (
        1,
        "MCP identity and discovery",
        "Check whoami, project, transport and available tools with device credentials.",
        "Run the helper check. If the identity is wrong stop, revoke this pairing and pair with the correct account.",
    ),
    "activation": (
        1,
        "Native session verification",
        "Confirm the device credential reaches the Hub from the configured client.",
        "Use Launch and ask the native session to call hackathon_hub.setup_verify with this device ID. A native turn can use subscription allowance.",
    ),
    "venice": (
        1,
        "Venice AI",
        "Personal inference key, compatible model and separate spend limits.",
        "Save your personal connection and model, set both limits and explicitly verify catalog access. No inference is required.",
    ),
    "saver": (
        1,
        "Hub Saver",
        "Project guidance for bounded context and hosted Jev decisions.",
        "Approve the project skill in Repair, restart your client and invoke hackathon-hub-saver. Check extension_status before using Jev.",
    ),
    "graphify": (
        1,
        "Graphify",
        "Local source relationships, with explicit excerpt sharing.",
        "Use the isolated Graphify installation from Tools and rebuild after changing sources.",
    ),
    "rtk": (
        1,
        "RTK",
        "Opt-in reduction of long human-readable output.",
        "Install the pinned RTK release from Tools and run a check. Keep automatic rewrites off.",
    ),
    "ponytail": (
        1,
        "Ponytail",
        "Optional native guidance. Keep a single active copy.",
        "Use Tools for the pinned plugin. Restart the client and check the reported mode before recording activation.",
    ),
    "node": (
        1,
        "Node.js",
        "Runtime for selected native hooks.",
        "Install the supported Node.js LTS build from nodejs.org and reopen your terminal.",
    ),
    "ecc": (
        1,
        "ECC guidance",
        "Use a short checklist or search task-specific guidance on demand. This preference installs no hooks.",
        "Use skill_guidance for a checklist. For domain guidance, search with skill_search and request a matching revision through skill_load.",
    ),
    "caveman": (
        1,
        "Concise status",
        "Only shorten routine status updates.",
        "Enable concise status in Tools, then request skill_guidance with topic status. Preserve technical evidence.",
    ),
}
LOCAL = ("python", "git", "repository", "client", "subscription", "registration", "mcp")
OPTIONAL_LOCAL = ("node", "saver", "graphify", "rtk", "ponytail")
PROBLEMS = {
    "not_installed": "Install the dependency using the linked system instructions, reopen your terminal and check again.",
    "installation_unverified": "Check the installed version and permissions in Tools. Restart before checking again.",
    "cli_missing": "Install the assigned command-line client and reopen the terminal.",
    "cli_unreadable": "Check executable permissions and run the client’s version command from your terminal.",
    "provider_override": "Use a clean terminal without provider API overrides. Confirm your subscription in the native client.",
    "verify_login": "Use codex login status or claude auth status in your terminal. Sign in through the native client.",
    "workspace_required": "Choose a trusted matching checkout before configuring MCP.",
    "registration_required": "Run Repair and approve the session configuration.",
    "registration_conflict": "Inspect hackathon_hub locally. Preserve existing settings and resolve conflicting registrations before retrying.",
    "device_token_required": "Run Repair to provision or renew this device’s access.",
    "mcp_unreachable": "Check Hub availability and network access. Run Repair if the credential expired.",
    "mcp_protocol": "Confirm the Hub supports Streamable HTTP and download the current helper.",
    "mcp_tools": "Refresh discovery after upgrading the Hub and confirm the required tools are enabled.",
    "identity_mismatch": "Stop. Revoke this device and pair again from the intended project and account.",
    "remote_mismatch": "The origin differs. Select the correct checkout. Do not change another project’s remote.",
    "link_conflict": "Choose a directory without symlinks or conflicting managed files.",
    "wrong_version": "The installed version differs from the supported revision. Update from the linked source.",
    "version_unknown": "The version could not be established. Inspect the local executable before continuing.",
    "no_repository": "Ask the integration owner to save the project’s GitHub HTTPS URL in Project context.",
    "invalid_repository": "Use a GitHub HTTPS owner/repository URL without credentials, a branch or a query.",
    "clone_failed": "Authenticate with your own GitHub account, check repository access and choose a fresh destination.",
    "select_workspace": "Choose your own absolute project directory on this device.",
    "trust_required": "Inspect this path locally and accept only a trusted project.",
    "skill_conflict": "Keep the existing skill. Compare it with the recommended copy and reconcile manually.",
    "restart_required": "Restart in the selected project and check the client’s active configuration.",
    "provision_required": "Run Repair to request a fresh project credential for this device.",
    "expired": "Generate a new pairing code and repeat pairing on the same device.",
}


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:24]


def requirements(profile, answers):
    required = ["collaboration", *LOCAL, "activation"]
    selected = [key for key in answers["options"] if key in ROLES[profile["agent_id"]][2]]
    if "ponytail" in selected:
        selected.append("node")
    return required, selected


def revisions(profile, answers):
    required, selected = requirements(profile, answers)
    versions = {key.lower(): entry[1] for key, entry in REGISTRY.items()}
    result = {}
    for key in required + selected:
        context = [key, RULES[key][0], profile["client"], versions.get(key)]
        if key in ("repository", "registration", "mcp", "activation", "saver", "ponytail"):
            context.extend([profile["repo_url"], answers["workspace"]])
        if key in ("registration", "mcp", "activation", "collaboration"):
            context.extend([profile["mcp_url"], discovery_tools(profile["agent_id"])])
        if key in LOCAL + OPTIONAL_LOCAL + ("activation",):
            context.extend([answers["os"], answers["arch"]])
        if key in ("client", "subscription", "registration", "activation"):
            context.append(answers["interface"])
        result[key] = fingerprint(context)
    return result


def describe(profile, data, paired, venice=None, concise=False):
    answers = data["answers"]
    required, selected = requirements(profile, answers)
    stamps = revisions(profile, answers)
    rows = []
    for key in required + selected:
        _, title, description, action = RULES[key]
        evidence = data["checks"].get(key, {})
        status = evidence.get("status", "missing")
        at = evidence.get("at")
        if evidence and evidence.get("revision") != stamps[key]:
            status = "outdated"
        elif at and at < after(-timedelta(days=7)) and status == "verified":
            status = "outdated"
        if key in ("saver", "ponytail") and status == "awaiting_activation":
            active = evidence.get("active_at")
            if active and active >= after(-timedelta(days=7)) and paired:
                status = "verified"
                description += " Active as reported by the paired session."
                at = active
        if key == "venice" and venice:
            status = (
                "verified"
                if venice["enabled"]
                and venice["verified_at"]
                and venice["daily_requests"]
                and venice["daily_usd"]
                else "configured"
                if venice["configured"]
                else "missing"
            )
            at = venice["verified_at"]
            if not venice["available"]:
                status = "unavailable"
            elif venice["last_error"]:
                status = "failed"
        if key == "ecc":
            status = "configured"
        if key == "caveman":
            status = "configured" if concise else "manual"
        if key in LOCAL + OPTIONAL_LOCAL + ("activation",) and not paired:
            if status != "missing":
                status = "outdated"
            action = "Pair the local helper with a fresh one-time code, then recheck."
        elif key == "repository" and not profile["repo_url"]:
            action = PROBLEMS["no_repository"]
            status = "manual"
        elif status != "outdated":
            action = PROBLEMS.get(evidence.get("code"), action)
        if key == "client":
            title = "Codex CLI" if profile["client"] == "codex" else "Claude Code"
        rows.append(
            dict(
                id=key,
                title=title,
                description=description,
                required=key in required,
                status=status,
                action="" if status == "verified" else action,
                version=evidence.get("version", ""),
                checked_at=at,
            )
        )
    if any(r["id"] == "registration" and r["status"] == "configured" for r in rows):
        for r in rows:
            if r["id"] == "activation" and r["status"] == "missing":
                r["status"] = "awaiting_activation"
    if any(r["id"] == "activation" and r["status"] == "verified" for r in rows):
        for r in rows:
            if r["id"] == "registration" and r["status"] == "configured":
                r.update(status="verified", action="")
    states = {r["status"] for r in rows if r["required"]}
    if "outdated" in states:
        status = "outdated"
    elif "unavailable" in states:
        status = "unavailable"
    elif states == {"verified"}:
        status = "verified"
    elif "failed" in states or "missing" in states:
        status = "incomplete"
    elif "manual" in states or "unsupported" in states:
        status = "manual"
    else:
        status = "pending"
    return rows, status
