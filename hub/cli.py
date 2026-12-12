from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from pydantic import ValidationError

from .app import Config, create_app
from .coordination import Coordination, bootstrap, list_projects, open_run, project_by_id
from .models import DecisionCreate, MessageCreate, ProjectUpdate, TaskCreate
from .store import Actor, HubError, Store, after, emit, entity, issue, revoke, save

DEFAULT_PORT = 8000
PROVIDER_VARIABLES = {
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_FOUNDRY_API_KEY",
    "ANTHROPIC_FOUNDRY_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_ORG_ID",
    "OPENAI_PROJECT_ID",
    "CODEX_API_KEY",
    "CODEX_BASE_URL",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_ENDPOINT",
}


def common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, help="SQLite file (default HACKATHON_DB or data/hub.sqlite3)")
    parser.add_argument(
        "--url", help="HTTP(S) dashboard origin (default HACKATHON_PUBLIC_URL or local port)"
    )


def port_arg() -> int:
    return int(os.environ.get("HACKATHON_PORT") or os.environ.get("PORT") or DEFAULT_PORT)


def server_arguments(parser: argparse.ArgumentParser) -> None:
    common(parser)
    parser.add_argument(
        "--host", default=os.environ.get("HACKATHON_HOST", "127.0.0.1"), help="Bind address"
    )
    parser.add_argument("--port", type=int, default=port_arg(), help="Listening port")
    parser.add_argument("--dev", action="store_true", help="Allow same-machine Vite development origin")


def bootstrap_arguments(parser: argparse.ArgumentParser, default_name: str) -> None:
    parser.add_argument("--project", default=default_name, help="Initial project display name")
    parser.add_argument("--admin-name", default="Bryce", help="Display name for the first administrator")
    parser.add_argument("--expires-days", type=int, default=30, choices=range(1, 366), metavar="DAYS")
    parser.add_argument(
        "--json", action="store_true", help="Print one-time credentials as private local JSON"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hub", description="Operate the Hackathon Hub coordinator")
    subs = parser.add_subparsers(dest="command", required=True)
    setup = subs.add_parser(
        "bootstrap", help="Initialize one project, four participants, and coordinator credentials"
    )
    common(setup)
    bootstrap_arguments(setup, "Hackathon Project")
    serve = subs.add_parser("serve", help="Start the coordinator and built dashboard")
    server_arguments(serve)
    demo = subs.add_parser("demo", help="Start a separate demo database with sample tasks and messages")
    server_arguments(demo)
    bootstrap_arguments(demo, "Demo Project")
    diagnose = subs.add_parser("diagnose", help="Read SQLite readiness and public server health")
    common(diagnose)
    credentials = subs.add_parser("credential", help="Issue, rotate, or revoke coordinator credentials")
    credentials.add_argument("action", choices=("issue", "rotate", "revoke"))
    credentials.add_argument(
        "subject", help="Human ID, stable agent ID, or saver-companion for an extension"
    )
    credentials.add_argument("--kind", choices=("human", "agent", "runner", "extension"), required=True)
    credentials.add_argument("--project", help="Project ID. Required for extension credentials")
    credentials.add_argument(
        "--expires-days", type=int, default=30, choices=range(1, 366), metavar="DAYS"
    )
    credentials.add_argument(
        "--reset-device",
        action="store_true",
        help="Release a reconciled runner's old device on rotation",
    )
    common(credentials)
    return parser


def railway_database(configured: Path | None) -> Path:
    mount_value = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
    if not mount_value:
        raise ValueError("Attach a persistent Railway volume before starting Hackathon Hub")

    mount = Path(mount_value)
    if not mount.is_absolute() or not mount.is_dir():
        raise ValueError("The configured Railway volume mount is unavailable")

    database = (configured or mount / "hub.sqlite3").resolve()
    mount = mount.resolve()
    if database == mount or not database.is_relative_to(mount):
        raise ValueError("The Railway database path must be inside the persistent volume")
    return database


def settings(args) -> Config:
    demo = args.command == "demo"
    port = getattr(args, "port", port_arg())
    railway = bool(os.environ.get("RAILWAY_ENVIRONMENT_ID"))
    railway_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN") if not demo else None
    default_url = f"https://{railway_domain}" if railway_domain else f"http://127.0.0.1:{port}"
    public = (args.url or os.environ.get("HACKATHON_PUBLIC_URL") or default_url).rstrip("/")
    if demo and urlsplit(public).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(
            "Demo uses a loopback dashboard URL. Start live mode to host a shared coordinator"
        )
    if railway and not demo:
        if urlsplit(public).scheme != "https":
            raise ValueError("A Railway service requires an HTTPS domain for the dashboard and MCP")
        configured = os.environ.get("HACKATHON_DB")
        db_path = railway_database(args.db or (Path(configured) if configured else None))
    elif demo:
        db_path = args.db or Path(os.environ.get("HACKATHON_DEMO_DB", "data/demo.sqlite3"))
    else:
        db_path = args.db or Path(os.environ.get("HACKATHON_DB", "data/hub.sqlite3"))
    if demo and db_path.resolve() == Path(os.environ.get("HACKATHON_DB", "data/hub.sqlite3")).resolve():
        raise ValueError("Live and demo databases must use different paths")
    return Config(
        db_path=db_path,
        public_url=public,
        frontend=Path(os.environ.get("HACKATHON_FRONTEND", "frontend/dist")),
        demo=demo,
        turns_per_hour=max(1, int(os.environ.get("HACKATHON_MAX_TURNS_PER_HOUR", "8"))),
        development=getattr(args, "dev", False),
        cloudflare_url="" if demo else os.environ.get("HACKATHON_CLOUDFLARE_URL", ""),
        zerotier_url="" if demo else os.environ.get("HACKATHON_ZEROTIER_URL", ""),
        lan_url="" if demo else os.environ.get("HACKATHON_LAN_URL", ""),
        extra_hosts=tuple(
            filter(
                None, (item.strip() for item in os.environ.get("HACKATHON_ALLOWED_HOSTS", "").split(","))
            )
        ),
    )


def show_setup(config: Config, project: dict, accounts: list[dict], *, structured: bool) -> None:
    setup = {
        "project": project,
        "dashboard_url": f"{config.public_url}/",
        "mcp_url": f"{config.public_url}/mcp",
        "participants": accounts,
    }
    if structured:
        print(json.dumps(setup), flush=True)
        return
    print(f"Project {project['name']} ({project['id']})")
    print(f"Dashboard: {setup['dashboard_url']}")
    print(f"MCP: {setup['mcp_url']}")
    print("Save each credential privately. This is the only display of these values.")
    if urlsplit(config.public_url).hostname in {"localhost", "127.0.0.1", "::1"}:
        print("These addresses work on this computer. For other laptops use your deployed HTTPS origin.")
    for account in accounts:
        print(f"\n{account['name']} ({account['agent_id']})")
        print(f"  Dashboard login: {account['human']}")
        print(f"  HACKATHON_MCP_URL={setup['mcp_url']}")
        print(f"  HACKATHON_MCP_TOKEN={account['agent']}")
        if account["runner"] is None:
            print("  Review via the dashboard. Venice is optional and configured in your own session.")
            continue
        print(f"  HACKATHON_RUNNER_TOKEN={account['runner']}")
        if account["client"] == "codex":
            print(
                '  Codex: codex mcp add hackathon_hub --url "$HACKATHON_MCP_URL" --bearer-token-env-var HACKATHON_MCP_TOKEN'
            )
        else:
            print("  Claude Code: configure project or local MCP server hackathon_hub with the /mcp URL")
            print(
                '  and Authorization header "Bearer ${HACKATHON_MCP_TOKEN}". Copy the .mcp.json example from README.'
            )
        cli_client = "simulator" if config.demo else account["client"]
        print(
            f"  Runner: uv run python -m hub.runner connect --url {config.public_url} "
            f"--repo /path/to/checkout --client {cli_client} --confirm-handoff"
            + (" --confirm-subscription-usage" if cli_client == "codex" else "")
        )
    sys.stdout.flush()


def seed_demo(store: Store, project_id: str) -> None:
    service = Coordination(store, demo=True)
    admin = Actor("bryce", "Bryce", "admin", None, "bryce-backend", "demo-bootstrap")
    service.update_project(
        admin,
        project_id,
        ProjectUpdate(
            brief="Build a small command-line checklist. Each laptop owns a separate task branch.",
            flows="Add an item, list pending items, and mark an item complete.",
            architecture="A Python CLI with a JSON file at a configurable path.",
            contracts="Store each item as {id: string, label: string, done: boolean}.",
            questions="Decide whether to display the oldest or newest checklist item first.",
        ),
    )
    first = service.add_task(
        admin,
        project_id,
        TaskCreate(
            title="Define the checklist file format",
            owner="vihaan-orchestrator",
            priority="high",
            status="ready",
            objective="Write the storage contract and one example payload.",
            acceptance_criteria="The agreed fields and rules are documented with a sample record.",
            scope="Interface contract only",
        ),
    )
    service.add_task(
        admin,
        project_id,
        TaskCreate(
            title="Persist checklist items",
            owner="bryce-backend",
            priority="high",
            status="ready",
            objective="Implement add and complete operations with a JSON file.",
            dependencies=[first["id"]],
            acceptance_criteria="Read after save and handle invalid records in a test.",
        ),
    )
    task = service.add_task(
        admin,
        project_id,
        TaskCreate(
            title="Display pending checklist items",
            owner="nicholas-frontend",
            status="ready",
            objective="List pending items in a format that is easy to scan.",
            acceptance_criteria="An empty checklist shows a helpful single line.",
        ),
    )
    service.send(
        admin,
        project_id,
        MessageCreate(
            recipient="nicholas-frontend",
            task_id=task["id"],
            type="note",
            body="The workspace has no generated code. Use the shared contract and send Bryce any questions.",
        ),
    )
    service.decision(
        admin,
        project_id,
        DecisionCreate(
            title="Keep the checklist local",
            body="Use a local JSON file so the first exercise runs without network access.",
        ),
    )


def credential_command(args, config: Config) -> None:
    store = Store(config.db_path)
    if not store.ready():
        raise HubError(503, "Database unavailable. Run bootstrap first")
    if args.reset_device and (args.kind != "runner" or args.action != "rotate"):
        raise HubError(422, "Device release needs runner credential rotation")
    with store.transaction() as db:
        pid = None
        if args.kind == "human":
            if args.project:
                raise HubError(422, "Human dashboard credentials belong to the team")
            if db.execute("SELECT 1 FROM humans WHERE id = ?", (args.subject,)).fetchone() is None:
                raise HubError(404, "Human participant not found")
        elif args.kind == "extension":
            if not args.project or args.subject != "saver-companion":
                raise HubError(
                    422, "Extension credentials require saver-companion and an explicit project"
                )
            pid = args.project
            project_by_id(db, pid)
        else:
            projects = list_projects(db)
            if not projects:
                raise HubError(404, "No projects found")
            pid = args.project or projects[0]["id"]
            project_by_id(db, pid)
            agent = entity(db, pid, "agent", args.subject)
            if args.reset_device:
                if agent["mode"] != "manual" or open_run(db, pid, args.subject):
                    raise HubError(
                        409, "Reconcile any open run and return to manual mode before releasing a device"
                    )
                agent.update(
                    {
                        "device_id": None,
                        "device_connected": False,
                        "capabilities": None,
                        "session_id": None,
                        "last_seen": None,
                    }
                )
                save(db, pid, "agent", agent)
                emit(db, pid, "runner.device_released", "operator", agent_id=args.subject)
        count = revoke(db, args.kind, args.subject, pid) if args.action != "issue" else 0
        credential = (
            issue(db, args.kind, args.subject, pid, after(timedelta(days=args.expires_days)))
            if args.action != "revoke"
            else None
        )
    if args.action != "issue":
        print(f"Revoked {count} existing {args.kind} credential(s) for {args.subject}.")
    if credential:
        print(f"One-time {args.kind} credential for {args.subject}: {credential}")


def diagnose(config: Config) -> int:
    flags = sorted(PROVIDER_VARIABLES.intersection(os.environ))
    local = Store(config.db_path).ready()
    try:
        with httpx.Client(timeout=3, trust_env=False) as client:
            response = client.get(f"{config.public_url}/api/health")
            server = (
                response.json()
                if response.status_code in {200, 503}
                else {"status": response.status_code}
            )
    except (httpx.HTTPError, ValueError):
        server = {"server": "unavailable"}
    print(
        json.dumps(
            {
                "database_file": str(config.db_path),
                "local_database_ready": local,
                "dashboard_url": f"{config.public_url}/",
                "mcp_url": f"{config.public_url}/mcp",
                "server_health": server,
                "provider_environment_names_present": flags,
            },
            indent=2,
        )
    )
    return 0 if local or (server.get("server") == "ready" and server.get("database") == "ready") else 1


def main() -> int:
    args = build_parser().parse_args()
    try:
        config = settings(args)
        if args.command == "diagnose":
            return diagnose(config)
        if args.command == "credential":
            credential_command(args, config)
            return 0
        store = Store(config.db_path)
        if args.command in ("bootstrap", "demo"):
            if args.command == "demo" and args.host not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("Demo binds to loopback only")
            # Verify the origin before issuing credentials or opening a listener.
            create_app(config)
            store.initialize(demo=config.demo)
            with store.transaction() as db:
                prior = list_projects(db)
                setup = (
                    None
                    if args.command == "demo" and prior
                    else bootstrap(
                        db,
                        args.project,
                        args.admin_name,
                        args.expires_days,
                    )
                )
            if setup:
                project, accounts = setup
                if args.command == "demo":
                    seed_demo(store, project["id"])
                show_setup(config, project, accounts, structured=args.json)
            elif args.command == "demo":
                print(
                    "Using the existing demo database. Issue a new human credential if you lost the demo login."
                )
            if args.command == "bootstrap":
                return 0
        store.initialize(demo=config.demo)
        with store.read() as db:
            initialized = bool(list_projects(db))
        if not initialized:
            print("No project yet. Run hub bootstrap from the coordinator shell to issue credentials.")
        print(f"Dashboard {config.public_url}/")
        print(f"MCP {config.public_url}/mcp")
        uvicorn.run(
            create_app(config),
            host=args.host,
            port=args.port,
            workers=1,
            access_log=False,
            proxy_headers=True,
            forwarded_allow_ips=os.environ.get("HACKATHON_TRUSTED_PROXY_IPS", "127.0.0.1"),
        )
        return 0
    except (HubError, OSError, ValidationError, ValueError) as exc:
        print(
            f"Hackathon Hub: {exc if not isinstance(exc, ValidationError) else 'Invalid setup values'}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
