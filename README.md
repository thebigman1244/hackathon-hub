# Hackathon Hub

[Sentinel changes and rollout](docs/sentinel.md) · [Event playbook](EVENT_PLAYBOOK.md) · [Local verification](IMPLEMENTATION_STATUS.md) · [Deferred checks](DEFERRED_CHECKS.md)

**Setup & readiness** — [Start the guided wizard](docs/onboarding.md) after upgrading the dashboard and coordinator together. Schema 7 preserves identity and project records while updating Jayus’s native setup and retaining scoped pairing. Live verification and rollout are pending.

A shared task board, durable inbox, and project log for Vihaan, Bryce, Nicholas and Jayus. The coordinator and dashboard run separately from the team's coding project. Each person keeps their own Git clone and native client sign-in.

The MacBook hosts the one writable Hub. Cloudflare Tunnel, ZeroTier and an authorized HTTPS route on the Mango LAN reach that same service. Each developer runs a native client locally. Vihaan coordinates work across Bryce, Nicholas and Jayus according to capacity. Assign independent reviews against exact Git revisions. See [Mac deployment](docs/deployment.md) and [recovery](docs/recovery.md).

## V2 upgrade

Read [implementation status](IMPLEMENTATION_STATUS.md) and [the verification checklist](DEFERRED_CHECKS.md) before rollout. This release adds [reviewer access](docs/membership.md), [files](docs/files.md), [reviews](docs/reviews.md), [personal Venice settings](docs/venice.md), [team memory](docs/memory.md) and a [tool registry](docs/skills.md). Existing Codex, Claude and Jev connections use the same coordinator. See [role packages](docs/team-packages.md) for setup.

**Existing installation** — Take a consistent off-device backup first. Use the same persistent database and public origin. Start the upgraded service once to migrate. Never bootstrap a second live team. Follow [recovery and host profiles](docs/recovery.md).

## New installation only

Use Python 3.12 or newer within the range in `pyproject.toml`, [uv](https://docs.astral.sh/uv/), and Node.js 24. Run these commands from this repository:

```sh
uv sync --locked
npm --prefix frontend ci
npm --prefix frontend run build
uv run hub bootstrap --project 'Hackathon Project' --url http://127.0.0.1:8765
uv run hub serve --port 8765
```

- Dashboard: [http://127.0.0.1:8765/](http://127.0.0.1:8765/)
- MCP: [http://127.0.0.1:8765/mcp](http://127.0.0.1:8765/mcp)
- Read-only diagnostics: `uv run hub diagnose --url http://127.0.0.1:8765`
- Model-free demo: run `uv run hub demo --port 8765` as an alternative to the live server. Use the URL and login printed by this command. Demo state is separate from team state.

Bootstrap initializes SQLite, registers the roster, creates the first project, and prints its project ID, the actual connection URLs, and one-time credentials. The default database file is `data/hub.sqlite3`. Keep credentials in a password manager and share each person's own credentials through a private channel. The dashboard accepts the human credential. Native MCP uses the agent credential. The runner uses its separate device credential and the same project's agent credential for the local native client's MCP calls.

| Person | Human login subject | Stable agent ID | Initial focus |
| --- | --- | --- | --- |
| Vihaan | `vihaan` | `vihaan-orchestrator` | Planning, coordination, dependencies and delegation |
| Bryce | `bryce` (admin) | `bryce-backend` | Backend, persistence, integration |
| Nicholas | `nicholas` | `nicholas-frontend` | Frontend, UX, client integration |
| Jayus | `jayus` | `jayus-reviewer` | Senior Engineer & Code Reviewer. Claude Code for implementation, debugging, QA and reviews. Optional personal Venice. |

Use the project and team controls to change roles, record the integration owner, and select a model. Manual sessions select the model inside their native client. In runner mode, a model configured on that laptop with `--model` takes precedence over the dashboard selection.

The loopback addresses work only on the machine running the coordinator. For remote laptops, set `HACKATHON_PUBLIC_URL` to the coordinator's actual HTTPS origin and share that address. See [Mac hosting and access routes](docs/deployment.md).

## Credentials and projects

Human credentials cover the team workspace. Agent and runner credentials cover one project. To connect a laptop to a dashboard project, sign in as Bryce, select that project, and open **Project → Issue credential**. Choose the participant and credential type, then copy the credential while it is visible and share it privately with that participant. Issue agent and runner credentials separately when the laptop uses runner mode.

Use the coordinator host's terminal to issue human credentials, or to rotate or revoke existing credentials. Pass the project ID for agent and runner credentials.

```sh
uv run hub credential issue bryce-backend --kind agent --project PROJECT_ID
uv run hub credential rotate vihaan-orchestrator --kind agent --project PROJECT_ID
uv run hub credential revoke nicholas --kind human
uv run hub credential rotate bryce-backend --kind runner --project PROJECT_ID --reset-device
```

The last command releases a reconciled device after an explicit return to manual mode. Use it when Bryce switches checkouts or laptops. Ordinary rotation keeps the registered device. Default credentials expire after 30 days. Restart native processes with replacement tokens when rotating credentials.

## Connect the laptops

Follow the [laptop setup guide](docs/laptops.md) for each person's commands, provider checks, and compatibility with the existing `.hackathon` packs. Start with manual mode to confirm each identity and test a round-trip message.

| Mode | Turn owner | Team visibility |
| --- | --- | --- |
| Manual, native coding participants | The participant starts and continues their local client | Durable MCP messages, tasks and self-reported progress |
| Codex runner, Bryce | The runner wakes one eligible turn in its dedicated checkout | Heartbeat, native run state, Git observations, pause and interrupt |
| Claude Code inbox watcher | Claude's native scheduler checks for and claims eligible work in an open local session | Last inbox check, task claims, and opt-in native activity |
| Demo simulator | A local test process | Simulated runs, clearly marked as demo |

## During the hackathon

Use the task board to break down work and prepare acceptance criteria. Set a task to Ready once its dependencies are complete and branch ownership is agreed. Workers should ask each other questions directly and reply in the same conversation. Use Review to hand off results and preserve evidence. Completion remains a task action, separate from a native turn finishing.

Use **Distribute work** to turn one brief into role-specific tasks. Review the suggested assignments and queue them together. Each Ready task carries the original brief and follows the same dispatch rules as an individually created task.

- **Pause** holds queued automatic dispatch. An existing turn can keep working.
- **Resume** makes eligible work available again. It leaves uncleared blockers and uncertain runs in place.
- **Interrupt** requests native cancellation for an active Codex turn. Watch for acknowledgment and the final native result. An offline device can still be editing.
- **Permission required** means the runner stopped short of a requested native permission. Review it locally, then use the manual handoff if needed.
- **Recovering a run** starts with the checkout, branch, current commit and native session. Do this before clearing an uncertain run or reassigning its work.

Keep branch pushes, PRs and merges explicit. Include the change summary, interface impact, tests, limitations, and next owner in each code handoff. Record commit links when the branch is available remotely. Treat a runner's Git reading as an observation and a person's test summary as reported evidence.

Use the [first-run exercise](examples/exercise/README.md) to try the full flow in a disposable repository.

## Development

```sh
uv run ruff check hub scripts tests
uv run pytest
npm --prefix frontend run build
```

The optional browser smoke test runs against a disposable SQLite database with a real coordinator and MCP connection. Build the dashboard first, then run `uv run --with playwright==1.66.0 python scripts/verify_dashboard.py --chrome /path/to/chrome`.

For dashboard hot reload, keep the coordinator running and set its port when starting Vite with `HACKATHON_PORT=8765 npm --prefix frontend run dev`. Open the Vite URL for local development. The Vite proxy forwards dashboard requests to the coordinator. Use the coordinator's `/mcp` address from clients in either development arrangement.

The coordinator uses FastAPI, transactional SQLite, SSE for live application events, and the official Python MCP SDK for Streamable HTTP. The runner uses outbound HTTP and a local Codex App Server stdio process. Private provider sign-in material remains inside the official clients.

- [MCP tool reference](docs/mcp.md)
- [Activity and native usage reporting](docs/activity-clients.md)
- [Shared saver and Mac companion](docs/saver.md)
- [Laptop setup and troubleshooting](docs/laptops.md)
- [Hosting and recovery](docs/deployment.md)
- [Verification and limits](docs/verification.md)
