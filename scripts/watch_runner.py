"""Watch a local participant's Hub runner without opening another editing session."""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import httpx

from hub.runner import coordinator_url

DEFAULT_CREDENTIALS = Path.home() / "Library/Application Support/Hackathon Hub/railway-credentials.json"
PHASES = {
    "starting": "Starting Codex",
    "working": "Codex is working",
    "tool": "Running a tool",
    "responding": "Codex is responding",
    "permission_required": "Waiting for a permission decision",
}


def terminal_text(value: str, limit: int = 240) -> str:
    return "".join(char if char.isprintable() else " " for char in value)[:limit]


def describe(state: dict, agent_id: str) -> tuple[str, ...]:
    agent = next(row for row in state["agents"] if row["id"] == agent_id)
    run = next((row for row in reversed(state["runs"]) if row["agent_id"] == agent_id), {})
    task_id = agent.get("current_task") or run.get("task_id")
    task = next((row for row in state["tasks"] if row["id"] == task_id), {})
    connected = agent["connection"] == "connected"
    paused = state["project"]["paused"] or agent["paused"]
    branch = (agent.get("git") or {}).get("branch")
    connection = "Runner connected" if connected else "Waiting for the runner connection"
    if paused:
        connection += " · dispatch paused"
    if branch:
        connection += f" · {terminal_text(branch, 100)}"
    lines = [connection]
    if task:
        lines.append(f"{terminal_text(task['title'])} · {task['status'].replace('_', ' ')}")
    if run:
        phase = "Turn " + run["state"].replace("_", " ")
        if run["state"] == "active":
            progress = run.get("progress") or {}
            phase = PHASES.get(progress.get("phase"), "Turn dispatched")
            if not connected:
                phase = "Turn awaiting runner reconnection"
            elif progress.get("tool"):
                phase += f" · {terminal_text(progress['tool'], 36)}"
            if count := progress.get("completed_tools"):
                phase += f" · {count} tools completed"
        lines.append(phase)
    if task.get("blocker") or run.get("error"):
        lines.append(terminal_text(task.get("blocker") or run["error"]))
    return tuple(lines)


def watch(client: httpx.Client, project: str, person: dict) -> None:
    params = {"project": project}
    previous: tuple[str, ...] = ()
    reconnecting = False
    signed_in = False

    def refresh():
        nonlocal previous, reconnecting
        response = client.get("/api/state", params=params)
        response.raise_for_status()
        lines = describe(response.json(), person["agent_id"])
        if lines != previous or reconnecting:
            print(f"\n{datetime.now().strftime('%H:%M:%S')}  " + "\n          ".join(lines), flush=True)
            previous = lines
        reconnecting = False

    while True:
        try:
            if not signed_in:
                client.post("/api/login", json={"token": person["human"]}).raise_for_status()
                signed_in = True
            refresh()
            with client.stream("GET", "/api/events", params=params, timeout=30) as events:
                events.raise_for_status()
                for line in events.iter_lines():
                    if line == "event: authentication":
                        signed_in = False
                        break
                    if line.startswith("data: "):
                        refresh()
        except httpx.HTTPError as error:
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
                if not signed_in:
                    raise ValueError("The dashboard credential is expired or invalid.") from None
                signed_in = False
            if not reconnecting:
                print("\nConnecting to live updates…", flush=True)
            reconnecting = True
        time.sleep(2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", type=Path, default=DEFAULT_CREDENTIALS)
    args = parser.parse_args()
    try:
        bundle = json.loads(args.credentials.read_text())
        person = next(row for row in bundle["participants"] if row["user_id"] == "bryce")
        origin = coordinator_url(bundle["dashboard_url"])
        print("Hackathon Hub · Codex live progress", flush=True)
        print("Ctrl+C closes this view. The runner stays connected.", flush=True)
        with httpx.Client(base_url=origin, trust_env=False, timeout=8) as client:
            watch(client, bundle["project"]["id"], person)
    except KeyboardInterrupt:
        return
    except (argparse.ArgumentTypeError, OSError, KeyError, StopIteration, ValueError) as error:
        parser.exit(1, f"Live view unavailable: {type(error).__name__}. Check your local Hub setup.\n")


if __name__ == "__main__":
    main()
