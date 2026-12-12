from __future__ import annotations

from datetime import timedelta

from . import capacity, workflow
from .coordination import (
    MAX_RUN_MESSAGES,
    OPEN_RUN_STATES,
    WAITING_RUN_STATES,
    blocked_task_follow_ups,
    check_task,
    dispatchable_tasks,
    mark_delivery,
    open_run,
    project_by_id,
    set_task_update,
)
from .models import GitState, Heartbeat, RunUpdate
from .store import Actor, HubError, Store, after, age_ms, emit, entities, entity, new_id, now, save

MIN_SECONDS_BETWEEN_TURNS = 2


def device_agent(db, actor: Actor, device: str, *, allow_register: bool = False) -> dict:
    if actor.role != "runner":
        raise HubError(403, "Runner credentials are required")
    agent = entity(db, actor.project_id, "agent", actor.id)
    if agent["device_id"] is None and not allow_register:
        raise HubError(409, "Register this runner with a heartbeat")
    if agent["device_id"] not in (None, device):
        raise HubError(409, "Another device owns this runner. Complete an explicit device handoff")
    return agent


def observation(git: GitState | None, existing: dict | None) -> dict | None:
    if git is None:
        return existing
    data = git.model_dump()
    data["source"] = "runner"
    data["received_at"] = now()
    return data


def active_payload(run: dict | None) -> dict | None:
    if run is None:
        return None
    return {key: run[key] for key in ("id", "state", "task_id", "interrupt")}


class Dispatch:
    def __init__(self, store: Store, demo: bool, turns_per_hour: int):
        self.store = store
        self.demo = demo
        self.turns_per_hour = turns_per_hour

    def heartbeat(self, actor: Actor, data: Heartbeat) -> dict:
        if data.expected_project_id not in (None, actor.project_id) or data.expected_agent_id not in (
            None,
            actor.id,
        ):
            raise HubError(403, "The runner credential does not match the checkout's registered scope")
        with self.store.transaction() as db:
            pid = actor.project_id
            agent = device_agent(db, actor, data.device, allow_register=True)
            project = project_by_id(db, pid)
            if self.demo != (data.capability == "simulator"):
                raise HubError(
                    403, "Simulation requires demo mode and demo runners must use the simulator"
                )
            if data.capability == "claude":
                raise HubError(422, "Claude Code supports a manual checkpoint")
            expected_client = {"codex": "codex", "manual_checkpoint": "claude"}.get(data.capability)
            if expected_client and agent["client"] != expected_client:
                raise HubError(403, "This participant uses a different native client")
            run = open_run(db, pid, actor.id)
            if agent["mode"] == "runner":
                reconnecting = not agent["device_connected"] or age_ms(agent["last_seen"]) >= 35_000
                git = observation(data.git, agent["git"])
                had_diagnostics = (agent["capabilities"], agent["client_version"], agent["blocker"])
                agent.update(
                    {
                        "device_id": data.device,
                        "device_connected": True,
                        "last_seen": now(),
                        "runner_credential_id": actor.credential_id,
                        "capabilities": data.capability,
                        "client_version": data.client_version,
                        "session_id": data.session_id or agent["session_id"],
                        "git": git,
                    }
                )
                if data.checkpoint or not agent["paused"]:
                    agent["blocker"] = data.checkpoint
                has_diagnostics = (agent["capabilities"], agent["client_version"], agent["blocker"])
                if reconnecting:
                    emit(db, pid, "runner.connected", actor.id, agent_id=actor.id, device=data.device)
                elif had_diagnostics != has_diagnostics:
                    emit(
                        db,
                        pid,
                        "runner.diagnostic",
                        actor.id,
                        agent_id=actor.id,
                        checkpoint=data.checkpoint,
                    )
                save(db, pid, "agent", agent)
            return {
                "demo": self.demo,
                "mode": agent["mode"],
                "paused": project["paused"] or agent["paused"],
                "agent_id": actor.id,
                "project_id": pid,
                "run": active_payload(run),
                "model": agent["model"],
            }

    def disconnect(self, actor: Actor, device: str) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            agent = device_agent(db, actor, device)
            if agent["device_connected"]:
                agent["device_connected"] = False
                save(db, pid, "agent", agent)
                emit(db, pid, "runner.disconnected", actor.id, agent_id=actor.id, device=device)
            return {"disconnected": True}

    def claim(self, actor: Actor, device: str) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            agent = device_agent(db, actor, device)
            project = project_by_id(db, pid)
            if (
                agent["mode"] != "runner"
                or not agent["device_connected"]
                or age_ms(agent["last_seen"]) >= 35_000
            ):
                raise HubError(409, "Runner mode and a current device connection are required")
            if (
                project["paused"]
                or agent["paused"]
                or agent["capabilities"] not in {"codex", "simulator"}
                or capacity.unavailable(db, pid, actor.id)
            ):
                return {"run": None}
            previous = open_run(db, pid, actor.id)
            if previous:
                # Claim is never a replay of input. The runner reconciles using heartbeat and its checkpoint.
                return {"run": None}
            runs = [run for run in entities(db, pid, "run") if run["agent_id"] == actor.id]
            if runs:
                remaining_cooldown = MIN_SECONDS_BETWEEN_TURNS * 1_000 - age_ms(runs[-1]["started_at"])
                if remaining_cooldown > 0:
                    return {"run": None, "retry_after_ms": max(1, round(remaining_cooldown))}
            cutoff = after(-timedelta(hours=1))
            if sum(run["started_at"] >= cutoff for run in runs) >= self.turns_per_hour:
                if not agent["blocker"].startswith("Dispatch turn limit"):
                    agent["blocker"] = (
                        "Dispatch turn limit reached. Queued work will wait for the rolling window."
                    )
                    save(db, pid, "agent", agent)
                    emit(db, pid, "runner.turn_limit", actor.id, agent_id=actor.id)
                return {"run": None}

            tasks = {task["id"]: task for task in entities(db, pid, "task")}
            choices = dispatchable_tasks(db, pid, tasks, actor.id)
            busy_task = next(
                (
                    task
                    for task in tasks.values()
                    if task["owner"] == actor.id and task["status"] == "in_progress"
                ),
                None,
            )
            all_messages = entities(db, pid, "message")
            inbox = [
                message
                for message in all_messages
                if message["recipient"] == actor.id and message["delivered_at"] is None
            ]
            from . import event

            task = choices[0] if choices and busy_task is None else None
            selected = task or busy_task

            def may_wake(item):
                if target := item.get("task_id"):
                    # Leave linked instructions in the inbox until their own task is claimed.
                    return bool(
                        selected
                        and selected["id"] == target
                        and workflow.eligible(db, pid, tasks, selected)
                    )
                return event.can_start(db, pid, busy_task or {"id": "", "kind": "feature"})

            instructions = [
                item
                for item in inbox
                if item["origin"] == "human"
                and item["type"] == "instruction"
                and not item.get("dispatched_at")
                and may_wake(item)
            ]
            follow_ups = blocked_task_follow_ups(tasks, all_messages, actor.id)
            wake_messages = instructions
            parked_ids = {item["id"] for items in follow_ups.values() for item in items}
            follow_ups = {
                tid: items
                for tid, items in follow_ups.items()
                if workflow.eligible(db, pid, tasks, tasks[tid])
            }
            messages = wake_messages + [
                item
                for item in inbox
                if item not in instructions
                and item["id"] not in parked_ids
                and item["type"] != "instruction"
            ]
            if task:
                trigger = task["updated_at"]
                original = task
                task = {**task, "status": "in_progress"}
                check_task(db, pid, task, original)
                task = set_task_update(db, pid, actor.id, task, "task.dispatched")
            elif instructions:
                trigger = instructions[0]["created_at"]
                task = busy_task
            elif follow_ups and busy_task is None:
                task_id, wake_messages = next(iter(follow_ups.items()))
                task = tasks[task_id]
                trigger = wake_messages[0]["created_at"]
                messages = wake_messages
            else:
                return {"run": None}
            messages = messages[:MAX_RUN_MESSAGES]
            # A crash between claim and handoff leaves an inspectable run instead of reissuing prompts.
            stamp = now()
            for item in messages:
                if item in wake_messages:
                    item["dispatched_at"] = stamp
                    save(db, pid, "message", item)
            run = save(
                db,
                pid,
                "run",
                {
                    "id": new_id("run"),
                    "agent_id": actor.id,
                    "task_id": task["id"] if task else None,
                    "device_id": device,
                    "state": "active",
                    "started_at": stamp,
                    "finished_at": None,
                    "error": "",
                    "output": "",
                    "interrupt": None,
                    "interrupt_support": True,
                    "metrics": {"dispatch_delay_ms": age_ms(trigger, stamp)},
                    "session_id": agent["session_id"],
                    "message_ids": [item["id"] for item in messages],
                    "source": agent["capabilities"],
                    "git": agent["git"],
                },
            )
            emit(
                db,
                pid,
                "run.dispatched",
                actor.id,
                agent_id=actor.id,
                run_id=run["id"],
                task_id=run["task_id"],
            )
            return {"run": {**run, "task": task, "messages": messages}}

    def report(self, actor: Actor, run_id: str, data: RunUpdate) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            agent = device_agent(db, actor, data.device)
            run = entity(db, pid, "run", run_id)
            if run["agent_id"] != actor.id or run["device_id"] != data.device:
                raise HubError(403, "The runner does not own this run")
            if run["state"] not in OPEN_RUN_STATES or run["state"] == "uncertain":
                if run["state"] == data.state:
                    return run
                raise HubError(409, "Run is closed or requires a human reconciliation")
            if data.interrupt and run["interrupt"] is None:
                raise HubError(409, "No interrupt request is pending")
            for message_id in data.delivered_ids:
                if message_id not in run["message_ids"]:
                    raise HubError(422, "Message was not part of this dispatch")
                mark_delivery(db, pid, actor.id, entity(db, pid, "message", message_id))
            if data.interrupt and run["interrupt"] != "completed":
                run["interrupt"] = data.interrupt
            run["metrics"].update(
                {key: value for key, value in data.metrics.items() if key != "dispatch_delay_ms"}
            )
            if data.output:
                run["output"] = data.output
            if data.session_id:
                run["session_id"] = agent["session_id"] = data.session_id
            if data.git:
                run["git"] = agent["git"] = observation(data.git, agent["git"])
            if data.progress:
                run["progress"] = data.progress.model_dump() | {"reported_at": now()}
            run["state"] = data.state
            if data.state == "rate_limited":
                capacity.hold(db, pid, actor.id)
            if data.state != "active":
                if data.state != "uncertain":
                    run["finished_at"] = now()
                if data.state != "completed":
                    run["error"] = data.detail or data.state.replace("_", " ").capitalize()
                    agent["blocker"] = run["error"]
                    if data.state in WAITING_RUN_STATES | {"uncertain"}:
                        agent["paused"] = True
                    if run["task_id"] and data.state != "uncertain":
                        task = entity(db, pid, "task", run["task_id"])
                        if task["status"] == "in_progress":
                            task.update({"status": "blocked", "blocker": run["error"]})
                            set_task_update(db, pid, actor.id, task, "task.runner_blocked")
            if data.detail and data.state == "active":
                run["detail"] = data.detail
            save(db, pid, "agent", agent)
            emit(
                db,
                pid,
                "activity.reported" if data.state == "active" and data.progress else f"run.{data.state}",
                actor.id,
                agent_id=actor.id,
                run_id=run_id,
                interrupt=run["interrupt"],
            )
            return save(db, pid, "run", run)
