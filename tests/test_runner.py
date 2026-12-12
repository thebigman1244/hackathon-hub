import asyncio
import os
import socket
import subprocess
from argparse import Namespace
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import uvicorn

from hub.app import Config, create_app
from hub.coordination import Coordination, bootstrap
from hub.dispatch import Dispatch
from hub.models import AgentUpdate, Heartbeat, TaskCreate
from hub.native import Codex, NativeError, native_env
from hub.runner import (
    LOCK_NAME,
    Journal,
    Runner,
    RunnerError,
    _checkout_lock,
    final_output,
    git_checkout,
    git_snapshot,
    turn_prompt,
)
from hub.store import Store, authenticate, entities


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "practice"
    path.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)

    git("init", "--initial-branch", "exercise")
    (path / "sample.txt").write_text("Initial commit\n")
    git("add", "sample.txt")
    git(
        "-c",
        "user.name=Runner test",
        "-c",
        "user.email=runner-test@example.invalid",
        "commit",
        "-m",
        "Initialize exercise",
    )
    return path


@asynccontextmanager
async def coordinator(root: Path, *, demo: bool):
    db = Store(root / "runner-test.sqlite3")
    db.initialize()
    with db.transaction() as conn:
        project, credentials = bootstrap(conn, "Runner acceptance test", "Bryce", 1)
        bryce = next(row for row in credentials if row["user_id"] == "bryce")
        vihaan = next(row for row in credentials if row["user_id"] == "vihaan")
        actor = authenticate(conn, bryce["human"], "human")
        runner = authenticate(conn, bryce["runner"], "runner")
    service = Coordination(db, demo=demo)
    service.update_agent(
        actor,
        project["id"],
        "bryce-backend",
        AgentUpdate(
            mode="runner",
            confirm_handoff=True,
            role="Integration",
        ),
    )
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(Config(db.path, public_url=url, demo=demo)),
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=1,
            )
        )
        listener.listen()
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.02)
            yield Namespace(
                url=url,
                db=db,
                project=project["id"],
                service=service,
                actor=actor,
                bryce=bryce,
                vihaan=vihaan,
                runner_actor=runner,
            )
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, 5)


def rows(context, kind: str) -> list[dict]:
    with context.db.read() as db:
        return entities(db, context.project, kind)


async def wait_for(predicate, timeout: float = 8):
    async with asyncio.timeout(timeout):
        while True:
            if value := predicate():
                return value
            await asyncio.sleep(0.04)


def launch(context, repo, journal, lock, client="simulator"):
    args = Namespace(
        url=context.url,
        client=client,
        timeout=15,
        model=None,
        share_output=False,
        simulated_duration=2.5,
    )
    return Runner(args, repo, journal, lock.fileno())


async def stop(runner: Runner, running: asyncio.Task) -> None:
    runner.stop.set()
    runner.wake.set()
    await asyncio.wait_for(running, 8)


def test_local_git_lock_journal_and_redaction(repo, monkeypatch):
    _, git_dir = git_checkout(repo)
    latest = git_snapshot(repo)["latest_commit"]
    assert latest
    assert not git_snapshot(repo)["dirty"]
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:example/sample.git"],
        check=True,
    )
    assert git_snapshot(repo)["commit_url"] == ""
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/origin/exercise", latest],
        check=True,
    )
    assert git_snapshot(repo)["commit_url"] == f"https://github.com/example/sample/commit/{latest}"

    with _checkout_lock(git_dir / LOCK_NAME):
        with pytest.raises(RunnerError, match="locked"):
            _checkout_lock(git_dir / LOCK_NAME)
        journal = Journal(git_dir, "https://example.invalid")
        journal.save(cursor=7)
        assert Journal(git_dir, "https://example.invalid").data["cursor"] == 7
        assert os.stat(journal.path).st_mode & 0o077 == 0

    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-example-value")
    monkeypatch.setenv("HACKATHON_MCP_TOKEN", "synthetic-agent-secret")
    monkeypatch.setenv("HACKATHON_RUNNER_TOKEN", "synthetic-device-secret")
    env = native_env(include_mcp=True)
    assert "OPENAI_API_KEY" not in env
    assert "HACKATHON_RUNNER_TOKEN" not in env
    assert "HACKATHON_MCP_TOKEN" in env
    assert (
        final_output("Bearer synthetic-agent-secret, hhub_human_0123456789abcdef")
        == "[redacted] [redacted]"
    )


def test_codex_limit_preflight_rejects_credits_and_usage(repo, monkeypatch):
    async def exercise():
        codex = Codex(repo, "http://127.0.0.1:8000/mcp", -1)
        limit = {"limitId": "codex", "credits": {"hasCredits": True}}

        async def reply(method, params, timeout=30):
            assert method == "account/rateLimits/read"
            return {"rateLimits": limit}

        monkeypatch.setattr(codex, "request", reply)
        with pytest.raises(NativeError) as blocked:
            await codex.check_usage()
        assert blocked.value.state == "authentication_required"
        limit.clear()
        limit.update({"limitId": "codex", "primary": {"usedPercent": 100}})
        with pytest.raises(NativeError) as exhausted:
            await codex.check_usage()
        assert exhausted.value.state == "rate_limited"
        limit["primary"]["usedPercent"] = 20
        await codex.check_usage()
        limit["spendControlReached"] = True
        with pytest.raises(NativeError) as spending_blocked:
            await codex.check_usage()
        assert spending_blocked.value.state == "rate_limited"
        limit.clear()
        with pytest.raises(NativeError) as unknown:
            await codex.check_usage()
        assert unknown.value.state == "authentication_required"

    asyncio.run(exercise())


def test_blocked_handoff_prompt_requires_verification_before_edits():
    prompt = turn_prompt(
        {
            "task": {
                "id": "task_demo",
                "status": "blocked",
                "blocker": "Waiting for teammate",
                "scope": "x" * 501,
            },
            "messages": [{"id": "reply_demo", "type": "reply", "task_id": "task_demo"}],
        }
    )
    assert "your own blocked work" in prompt
    assert "Waiting for teammate" in prompt
    assert "Verify the reported work and the task dependencies locally" in prompt
    assert "hackathon_hub.read_inbox before editing" in prompt


def test_codex_progress_reports_live_lifecycle_without_tool_contents(repo, tmp_path, monkeypatch):
    async def exercise():
        async with coordinator(tmp_path, demo=False) as context:
            monkeypatch.setenv("HACKATHON_RUNNER_TOKEN", context.bryce["runner"])
            monkeypatch.setenv("HACKATHON_MCP_TOKEN", context.bryce["agent"])
            monkeypatch.setattr("hub.runner.native_version", lambda client: "1.0.0")
            monkeypatch.setattr("hub.runner.PROGRESS_INTERVAL", 0.03)
            _, git_dir = git_checkout(repo)
            with _checkout_lock(git_dir / LOCK_NAME) as lock:
                journal = Journal(git_dir, context.url)
                journal.save()
                runner = launch(context, repo, journal, lock, client="codex")
                codex = runner.codex
                assert codex
                release = asyncio.Event()
                item_params = {
                    "threadId": "thread-test",
                    "turnId": "turn-test",
                    "item": {
                        "type": "commandExecution",
                        "id": "command-test",
                        "command": "private-command",
                    },
                }

                async def execute(run, _git, _delay, _model):
                    codex.thread_id = "thread-test"
                    codex.turn_id = "turn-test"
                    codex.in_turn = True
                    try:
                        codex._notify("item/started", item_params | {"turnId": "other-turn"})
                        assert codex.progress()["phase"] == "starting"
                        codex._notify("item/started", item_params)
                        await release.wait()
                        codex._notify("item/completed", item_params)
                        journal.save(result={"state": "completed", "progress": codex.progress()})
                        runner.wake.set()
                    finally:
                        codex.in_turn = False

                monkeypatch.setattr(runner, "execute", execute)
                context.service.add_task(
                    context.actor,
                    context.project,
                    TaskCreate(title="Report live progress", status="ready", owner="bryce-backend"),
                )
                running = asyncio.create_task(runner.run())
                try:
                    active = await wait_for(
                        lambda: next((run for run in rows(context, "run") if run.get("progress")), None)
                    )
                    assert active["state"] == "active"
                    progress = active["progress"]
                    assert (progress["phase"], progress["tool"], progress["completed_tools"]) == (
                        "tool",
                        "command",
                        0,
                    )
                    assert progress["reported_at"]
                    assert "private-command" not in str(active)
                    release.set()
                    completed = await wait_for(
                        lambda: next(
                            (run for run in rows(context, "run") if run["state"] == "completed"), None
                        )
                    )
                    assert completed["progress"]["completed_tools"] == 1
                    assert completed["progress"]["tool"] is None
                finally:
                    release.set()
                    await stop(runner, running)

    asyncio.run(exercise())


def test_real_http_sse_simulator_pause_interrupt_and_reconnect(repo, tmp_path, monkeypatch):
    async def exercise():
        async with coordinator(tmp_path, demo=True) as context:
            monkeypatch.setenv("HACKATHON_RUNNER_TOKEN", context.bryce["runner"])
            _, git_dir = git_checkout(repo)
            with _checkout_lock(git_dir / LOCK_NAME) as lock:
                journal = Journal(git_dir, context.url)
                journal.save()
                runner = launch(context, repo, journal, lock)
                running = asyncio.create_task(runner.run())
                try:
                    await wait_for(lambda: journal.data.get("scope"))
                    first = context.service.add_task(
                        context.actor,
                        context.project,
                        TaskCreate(
                            title="Assigned exercise",
                            status="ready",
                            owner="bryce-backend",
                            branch="exercise",
                        ),
                    )
                    active = await wait_for(
                        lambda: next(
                            (run for run in rows(context, "run") if run["task_id"] == first["id"]),
                            None,
                        )
                    )
                    assert active["state"] == "active"
                    await wait_for(lambda: (journal.data.get("run") or {}).get("turn"))
                    second = context.service.add_task(
                        context.actor,
                        context.project,
                        TaskCreate(
                            title="Queue behind active work",
                            status="ready",
                            owner="bryce-backend",
                        ),
                    )
                    context.service.control(context.actor, context.project, None, "pause")
                    context.service.control(context.actor, context.project, "bryce-backend", "interrupt")
                    await wait_for(lambda: rows(context, "run")[0]["state"] == "interrupted")
                    assert rows(context, "run")[0]["interrupt"] == "completed"
                    assert len(rows(context, "run")) == 1
                    assert journal.data["cursor"] > 0
                finally:
                    await stop(runner, running)
                context.service.control(context.actor, context.project, None, "resume")
                restored = Journal(git_dir, context.url)
                assert restored.data["device"] == journal.data["device"]
                assert restored.data["cursor"] == journal.data["cursor"]
                reconnected = launch(context, repo, restored, lock)
                running = asyncio.create_task(reconnected.run())
                try:
                    completed = await wait_for(
                        lambda: next(
                            (
                                run
                                for run in rows(context, "run")
                                if run["task_id"] == second["id"] and run["state"] == "completed"
                            ),
                            None,
                        ),
                        timeout=16,
                    )
                    assert completed["source"] == "simulator"
                    assert completed["git"]["latest_commit"] == git_snapshot(repo)["latest_commit"]
                    assert completed["metrics"]["duration_ms"] >= 2400
                finally:
                    await stop(reconnected, running)
            assert any(
                row["kind"] == "runner.connected"
                for row in context.service.state(context.actor, context.project, True)["events"]
            )

    asyncio.run(exercise())


def test_unfinished_dispatch_is_reconciled_without_replay(repo, tmp_path, monkeypatch):
    async def exercise():
        async with coordinator(tmp_path, demo=True) as context:
            monkeypatch.setenv("HACKATHON_RUNNER_TOKEN", context.bryce["runner"])
            _, git_dir = git_checkout(repo)
            with _checkout_lock(git_dir / LOCK_NAME) as lock:
                journal = Journal(git_dir, context.url)
                journal.save()
                dispatcher = Dispatch(context.db, True, 8)
                dispatcher.heartbeat(
                    context.runner_actor,
                    Heartbeat(
                        device=journal.data["device"],
                        capability="simulator",
                    ),
                )
                original = context.service.add_task(
                    context.actor,
                    context.project,
                    TaskCreate(
                        title="Work with unconfirmed side effects",
                        status="ready",
                        owner="bryce-backend",
                    ),
                )
                claim = dispatcher.claim(context.runner_actor, journal.data["device"])
                assert claim["run"]["task_id"] == original["id"]
                runner = launch(context, repo, journal, lock)
                running = asyncio.create_task(runner.run())
                try:
                    await wait_for(lambda: rows(context, "run")[0]["state"] == "uncertain")
                    assert len(rows(context, "run")) == 1
                    assert rows(context, "task")[0]["status"] == "in_progress"
                    assert "may have run" in rows(context, "run")[0]["error"]
                finally:
                    await stop(runner, running)

    asyncio.run(exercise())


def test_mcp_credential_must_match_runner_identity(repo, tmp_path, monkeypatch):
    async def exercise():
        async with coordinator(tmp_path, demo=False) as context:
            monkeypatch.setenv("HACKATHON_RUNNER_TOKEN", context.bryce["runner"])
            _, git_dir = git_checkout(repo)
            with _checkout_lock(git_dir / LOCK_NAME) as lock:
                runner = launch(context, repo, Journal(git_dir, context.url), lock, client="codex")
                try:
                    monkeypatch.setenv("HACKATHON_MCP_TOKEN", context.vihaan["agent"])
                    scope = [context.project, "bryce-backend"]
                    with pytest.raises(NativeError, match="different project or agent"):
                        await runner.verify_agent_token(scope)
                    monkeypatch.setenv("HACKATHON_MCP_TOKEN", context.bryce["agent"])
                    await runner.verify_agent_token(scope)
                finally:
                    await runner.api.aclose()

    asyncio.run(exercise())


def test_reconnect_scope_mismatch_cannot_register_a_device(repo, tmp_path, monkeypatch):
    async def exercise():
        async with coordinator(tmp_path, demo=True) as context:
            context.service.update_agent(
                context.actor,
                context.project,
                "vihaan-orchestrator",
                AgentUpdate(mode="runner", confirm_handoff=True, role="Planning"),
            )
            monkeypatch.setenv("HACKATHON_RUNNER_TOKEN", context.vihaan["runner"])
            _, git_dir = git_checkout(repo)
            with _checkout_lock(git_dir / LOCK_NAME) as lock:
                journal = Journal(git_dir, context.url)
                journal.save(scope=[context.project, "bryce-backend"])
                runner = launch(context, repo, journal, lock)
                with pytest.raises(RunnerError, match="registered checkout scope"):
                    await runner.run()
            vihaan = next(a for a in rows(context, "agent") if a["id"] == "vihaan-orchestrator")
            assert vihaan["device_id"] is None
            assert vihaan["device_connected"] is False

    asyncio.run(exercise())
