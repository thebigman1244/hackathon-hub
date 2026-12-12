"""Exercise the built dashboard and real MCP transport on a disposable coordinator."""

from __future__ import annotations

import argparse
import asyncio
import socket
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from playwright.sync_api import Page, expect, sync_playwright

from hub.app import Config, create_app
from hub.coordination import bootstrap
from hub.store import Store, after, issue


async def mcp_exchange(origin: str, token: str, commands: list[tuple[str, dict]]) -> list:
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token}) as http:
        async with streamable_http_client(origin + "/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                outputs = []
                for tool, args in commands:
                    result = await session.call_tool(tool, args)
                    assert not result.isError, f"MCP tool failed: {tool}"
                    output = result.structuredContent
                    outputs.append(output.get("result", output) if output else None)
                return outputs


async def clarification(origin: str, credentials: dict[str, str], task_id: str) -> None:
    (question,) = await mcp_exchange(
        origin,
        credentials["nicholas-frontend"],
        [
            (
                "send_message",
                {
                    "message": {
                        "recipient": "bryce-backend",
                        "type": "question",
                        "task_id": task_id,
                        "body": "Is availability a JSON boolean?",
                    }
                },
            )
        ],
    )
    assert question["delivered_at"] is None
    inbox, acknowledgment, reply = await mcp_exchange(
        origin,
        credentials["bryce-backend"],
        [
            ("read_inbox", {}),
            ("acknowledge_message", {"message_id": question["id"]}),
            (
                "send_message",
                {
                    "message": {
                        "recipient": "nicholas-frontend",
                        "body": "Yes, available is a JSON boolean.",
                        "reply_to": question["id"],
                    }
                },
            ),
        ],
    )
    assert question["id"] in {message["id"] for message in inbox}
    assert acknowledgment["acknowledged_at"]
    assert reply["reply_to"] == question["id"] and reply["task_id"] == task_id


def new_task(page: Page, title: str, owner: str) -> None:
    page.get_by_role("button", name="New task", exact=True).click()
    form = page.get_by_role("dialog")
    form.get_by_label("Title", exact=True).fill(title)
    form.get_by_label("Objective").fill("Implement the agreed availability contract.")
    form.get_by_label("Owner").select_option(owner)
    form.get_by_label("Priority").select_option("high")
    form.get_by_label("Status").select_option("ready")
    form.get_by_label("Acceptance criteria").fill("Verify against the recorded interface decision.")
    form.get_by_role("button", name="Create task").click()
    expect(form).to_be_hidden()
    expect(page.get_by_role("button", name=title, exact=True)).to_be_visible()


def saver_walkthrough(page: Page, origin: str, project: str, task_id: str, agent_token: str) -> None:
    page.get_by_role("link", name="Saver", exact=True).click()
    expect(page.get_by_role("heading", name="Shared companion")).to_be_visible()
    expect(page.get_by_text("No decision jobs for this project.")).to_be_visible()
    page.get_by_role("button", name="Enable Saver", exact=True).click()
    expect(page.get_by_role("button", name="Disable Saver", exact=True)).to_be_visible()
    page.get_by_label("Requested Ponytail mode for Bryce").select_option("lite")
    page.locator(".saver-job").filter(
        has=page.get_by_role("heading", name="Bryce", exact=True)
    ).get_by_role("button", name="Save preference").click()
    expect(page.get_by_text("Saver settings saved.")).to_be_visible()
    current = page.request.get(origin + "/api/saver", params={"project": project}).json()
    assert current["enabled"]
    bryce_preference = next(item for item in current["pony_tail"] if item["agent_id"] == "bryce-backend")
    assert bryce_preference["requested"] == "lite" and bryce_preference["effective"] is None
    page.get_by_role("button", name="Issue companion credential").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Issue companion credential")).to_be_visible()
    dialog.get_by_role("button", name="Issue credential", exact=True).click()
    expect(dialog.get_by_label("Extension token")).to_be_visible()
    extension_token = dialog.get_by_label("Extension token").input_value()
    assert extension_token.startswith("hhub_extension_")
    dialog.get_by_role("button", name="Done", exact=True).click()
    expect(dialog).to_have_count(0)
    assert "hhub_extension_" not in (page.content())
    bridge = origin + "/api/extensions/v1"
    headers = {"Authorization": "Bearer " + extension_token}
    device = {"device_id": "dashboard-browser-fixture"}
    registered = page.request.post(
        bridge + "/register",
        headers=headers,
        data={
            **device,
            "protocol": "hh-extension/1",
            "ready": True,
            "paused": False,
            "provider": "openrouter",
            "model": "typesafe/jev-1.14-20261014",
        },
    )
    assert registered.ok and registered.json()["project_id"] == project

    def call(tool, args):
        with ThreadPoolExecutor(max_workers=1) as worker:
            (output,) = worker.submit(
                asyncio.run, mcp_exchange(origin, agent_token, [(tool, args)])
            ).result(timeout=15)
        return output

    question = {"available": {"type": "noul", "instructions": "Does the contract define a boolean?"}}
    decision = {
        "task_id": task_id,
        "wait_ms": 0,
        "questions": question,
        "references": [{"kind": "task", "id": task_id}],
        "evidence": "The availability response contains a JSON boolean.",
    }
    queued = call("saver_decide", decision)
    assert queued["status"] == "pending"
    job_id = queued["job_id"]
    job = page.locator(".saver-job").filter(has_text=job_id)
    post_job = f"{bridge}/jobs/{job_id}"

    def report(body):
        claimed = page.request.post(bridge + "/jobs/claim", headers=headers, data=device)
        assert claimed.ok and claimed.json()["job"]["id"] == job_id
        attempt = {**device, "attempt_id": claimed.json()["job"]["attempt_id"]}
        assert page.request.post(post_job + "/requested", headers=headers, data=attempt).ok
        posted = page.request.post(
            post_job + "/result", headers=headers, data={**attempt, "result": body}
        )
        assert posted.ok and posted.json()["current"]

    report(
        {
            "status": "unavailable",
            "reason": "Fixture timed out.",
            "uncertain": True,
            "error_code": "timeout",
            "provider_request": True,
            "request_count": 1,
        }
    )
    expect(job.get_by_role("button", name="Review retry")).to_be_visible()
    job.get_by_role("button", name="Review retry").click()
    expect(
        dialog.get_by_text("Retrying can send another billable request.", exact=False)
    ).to_be_visible()
    dialog.get_by_role("button", name="Queue retry").click()
    expect(job.get_by_text("Queued", exact=True)).to_be_visible()

    report(
        {
            "status": "ok",
            "model": "typesafe/jev-1.14-20261014",
            "provider_request": True,
            "request_count": 1,
            "answers": {"available": {"type": "noul", "noul": 0.92}},
            "latency_ms": 180,
            "usage": {"input_tokens": 700, "output_tokens": 40, "estimated_usd": 0.0000294},
        }
    )
    expect(job.get_by_text("Result stored", exact=True)).to_be_visible()
    job.get_by_text("Job details", exact=True).click()
    expect(job.get_by_role("heading", name="Source references")).to_be_visible()
    expect(job.get_by_text("180 ms", exact=True)).to_be_visible()
    expect(job.locator("pre")).to_contain_text('"noul": 0.92')
    expect(page.get_by_text("700 in, 40 out", exact=True)).to_be_visible()
    assert call("saver_job_result", {"job_id": job_id})["status"] == "ok"
    expect(job.get_by_text("Result fetched", exact=True)).to_be_visible()

    second = call("saver_decide", {**decision, "evidence": "A second decision with distinct evidence."})
    other = page.locator(".saver-job").filter(has_text=second["job_id"])
    other.get_by_role("button", name="Cancel job", exact=True).click()
    dialog.get_by_role("button", name="Cancel job", exact=True).click()
    expect(other.get_by_text("Cancelled", exact=True)).to_be_visible()
    page.get_by_role("button", name="Disable Saver", exact=True).click()
    expect(page.get_by_role("button", name="Enable Saver", exact=True)).to_be_visible()


def activity_walkthrough(page: Page, origin: str, project: str) -> None:
    page.get_by_role("link", name="Activity & Usage", exact=True).click()
    expect(page.get_by_role("heading", name="Agent activity")).to_be_visible()
    bryce = page.get_by_role("article", name="Bryce")
    expect(bryce.get_by_text("No native reports")).to_be_visible()
    expect(bryce.get_by_text("MCP seen recently", exact=True)).to_be_visible()
    expect(
        page.get_by_role("region", name="Recent activity").get_by_text("Call completed").first
    ).to_be_visible()

    share = bryce.get_by_role("button", name="Share native usage")
    share.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Share native usage")).to_be_visible()
    dialog.get_by_role("button", name="Issue credential").click()
    field = dialog.get_by_label("Usage credential")
    expect(field).to_be_focused()
    token = field.input_value()
    assert token.startswith("hhub_activity_") and token not in page.url
    with page.expect_download() as fetched:
        dialog.get_by_role("link", name="Download usage reporter").click()
    assert fetched.value.suggested_filename == "activity_client.py"
    assert fetched.value.path().read_bytes() == Path("hub/activity_client.py").read_bytes()
    dialog.get_by_role("button", name="Done").click()
    expect(dialog).to_be_hidden()
    expect(bryce.get_by_text("Awaiting first report")).to_be_visible()
    assert token not in page.content()

    def report(batch: str, **fields):
        return page.request.post(
            origin + "/api/activity/report",
            headers={"Authorization": f"Bearer {token}"},
            data={"source": "codex", "batch_id": batch, **fields},
        )

    assert report(
        "browser-first",
        usage={"input_tokens": 400, "output_tokens": 52, "cached_input_tokens": 37, "total_tokens": 452},
        events=[
            {"kind": "turn_started"},
            {"kind": "tool_completed", "tool": "file_edit", "duration_ms": 1431.0},
        ],
    ).ok
    expect(bryce.get_by_text("452", exact=True)).to_be_visible()
    recent = page.get_by_role("region", name="Recent activity")
    expect(recent.get_by_text("Tool completed", exact=True)).to_be_visible()
    expect(recent.get_by_text("1.4 s", exact=True)).to_be_visible()
    expect(recent.get_by_text("Turn started", exact=True)).to_be_visible()
    expect(bryce.get_by_text("Native turn running", exact=True)).to_be_visible()
    assert report("browser-finished", events=[{"kind": "turn_finished", "duration_ms": 6200.0}]).ok
    expect(bryce.get_by_text("Native session idle", exact=True)).to_be_visible()

    switcher = page.locator("#project-select")
    other_project = next(
        option.get_attribute("value")
        for option in switcher.locator("option").all()
        if option.get_attribute("value") != project
    )
    switcher.select_option(other_project)
    expect(page.get_by_role("article", name="Bryce").get_by_text("No native reports")).to_be_visible()
    expect(page.get_by_text("452", exact=True)).to_have_count(0)
    switcher.select_option(project)
    expect(bryce.get_by_text("452", exact=True)).to_be_visible()

    bryce.get_by_role("button", name="Stop sharing").click()
    dialog.get_by_role("button", name="Revoke credential").click()
    expect(dialog).to_be_hidden()
    expect(bryce.get_by_text("452", exact=True)).to_be_visible()
    assert report("browser-revoked", events=[{"kind": "session_ended"}]).status == 401

    activity_route = "**/api/activity?*"
    page.get_by_role("link", name="Overview", exact=True).click()
    page.route(
        activity_route, lambda route: route.fulfill(status=503, json={"detail": "Fixture unavailable"})
    )
    page.get_by_role("link", name="Activity & Usage", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("Usage could not refresh")
    page.unroute(activity_route)
    page.get_by_role("button", name="Retry activity").click()
    expect(bryce.get_by_text("452", exact=True)).to_be_visible()


def distribution_walkthrough(page: Page, origin: str, project: str) -> None:
    page.get_by_role("link", name="Distribute work", exact=True).click()
    brief = (
        "Build a login page with accessible fields. Implement an authentication endpoint using sessions."
    )
    expect(page.get_by_role("checkbox", name="Vihaan")).not_to_be_checked()
    expect(page.get_by_role("checkbox", name="Bryce")).to_be_checked()
    expect(page.get_by_role("checkbox", name="Nicholas")).to_be_checked()
    expect(page.get_by_role("button", name="Preview assignments")).to_be_disabled()
    page.get_by_label("Allocation strategy").select_option("layers")
    page.get_by_label("Project brief", exact=True).fill(brief)
    page.get_by_role("button", name="Preview assignments").click()
    expect(page.get_by_role("heading", name="Review assignments")).to_be_focused()
    bryce = page.get_by_role("group", name="Task for Bryce")
    nicholas = page.get_by_role("group", name="Task for Nicholas")
    expect(bryce).to_be_visible()
    expect(nicholas).to_be_visible()
    expect(page.get_by_role("group", name="Task for Vihaan")).to_have_count(0)
    bryce.get_by_label("Task title").fill("Implement login endpoint")
    nicholas.get_by_label("Task title").fill("Build login form")
    page.get_by_role("button", name="Queue tasks").click()
    expect(page.get_by_role("heading", name="Tasks queued")).to_be_focused()
    expect(page.get_by_text("Implement login endpoint", exact=True)).to_be_visible()
    expect(page.get_by_text("Build login form", exact=True)).to_be_visible()
    saved = page.request.get(origin + "/api/state", params={"project": project}).json()
    assignments = {
        item["title"]: item
        for item in saved["tasks"]
        if item["title"] in {"Implement login endpoint", "Build login form"}
    }
    assert assignments["Implement login endpoint"]["owner"] == "bryce-backend"
    assert assignments["Build login form"]["owner"] == "nicholas-frontend"
    assert all(task["status"] == "ready" and brief in task["scope"] for task in assignments.values())
    page.get_by_role("button", name="Distribute another brief").click()
    expect(page.get_by_label("Project brief", exact=True)).to_be_focused()


def walkthrough(page: Page, origin: str, store: Store, token: str, screenshots: Path | None) -> None:
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    shared_page = "https://dashboard-share.example/"
    page.route(
        shared_page,
        lambda route: route.fulfill(
            content_type="text/html", body=f'<a href="{origin}/">Open dashboard</a>'
        ),
    )
    page.goto(shared_page)
    with page.expect_response(origin + "/") as navigation:
        page.get_by_role("link", name="Open dashboard").click()
    assert navigation.value.status == 200
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    page.get_by_label("Dashboard credential").fill("wrong-test-credential")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_contain_text("Invalid")
    page.get_by_label("Dashboard credential").fill(token)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Team overview")).to_be_visible()

    page.get_by_role("button", name="New project").click()
    form = page.get_by_role("dialog")
    form.get_by_label("Project name").fill("Availability Exercise")
    form.get_by_label("Project brief").fill("Exercise direct coordination across two independent tasks.")
    form.get_by_role("button", name="Create project").click()
    expect(form).to_be_hidden()
    expect(page.locator(".project-name")).to_have_text("Availability Exercise")
    expect(page.get_by_text("No open tasks.", exact=False)).to_be_visible()
    project = page.locator("#project-select").input_value()

    page.get_by_role("link", name="Project context").click()
    expect(
        page.get_by_text("Exercise direct coordination across two independent tasks.")
    ).to_be_visible()
    page.get_by_role("button", name="Issue credential").click()
    form.get_by_label("Participant").select_option("bryce-backend")
    with page.expect_response(
        lambda response: "/api/credentials?" in response.url and response.request.method == "POST"
    ) as issuance:
        form.get_by_role("button", name="Issue credential").click()
    assert issuance.value.status == 201
    assert issuance.value.headers["cache-control"] == "no-store"
    token_field = form.get_by_label("HACKATHON_MCP_TOKEN")
    expect(token_field).to_be_focused()
    bryce_agent_credential = token_field.input_value()
    assert len(bryce_agent_credential) > 20
    assert bryce_agent_credential not in page.url
    form.get_by_role("button", name="Done").click()
    expect(page.get_by_label("HACKATHON_MCP_TOKEN")).to_have_count(0)
    page.get_by_role("button", name="Record decision").click()
    form.get_by_label("Title").fill("Availability contract")
    form.get_by_label("Decision or correction").fill(
        'GET /api/availability returns {"available": true}.'
    )
    form.get_by_role("button", name="Record decision").click()
    expect(form).to_be_hidden()
    expect(page.get_by_role("heading", name="Availability contract")).to_be_visible()

    page.get_by_role("link", name="Tasks", exact=True).click()
    page.get_by_role("link", name="Skip to workspace").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("main")).to_be_focused()
    assert page.evaluate("location.hash") == "#tasks"
    new_task(page, "Add availability endpoint", "bryce-backend")
    new_task(page, "Render availability status", "nicholas-frontend")
    page.locator(".filter-row").get_by_label("Owner").select_option("bryce-backend")
    expect(page.get_by_role("button", name="Render availability status")).to_have_count(0)
    page.locator(".filter-row").get_by_label("Owner").select_option("")
    page.get_by_role("button", name="Add availability endpoint").focus()
    page.keyboard.press("Enter")
    expect(form.get_by_label("Title")).to_have_value("Add availability endpoint")
    task_state = page.request.get(origin + "/api/state", params={"project": project}).json()
    task = next(task for task in task_state["tasks"] if task["owner"] == "bryce-backend")
    task_id = task["id"]
    form.get_by_label("Objective").fill("Unsaved local edit.")
    external_update = page.request.patch(
        origin + f"/api/tasks/{task_id}",
        params={"project": project},
        data={"revision": task["revision"], "objective": "Updated in a second session."},
    )
    assert external_update.ok
    expect(form.get_by_role("alert")).to_contain_text("This task changed")
    expect(form.get_by_role("button", name="Save task")).to_have_count(0)
    form.get_by_role("button", name="Load current version").click()
    expect(form.get_by_label("Objective")).to_have_value("Updated in a second session.")
    page.keyboard.press("Escape")
    expect(form).to_be_hidden()

    with store.transaction() as db:
        tokens = {
            "bryce-backend": bryce_agent_credential,
            "nicholas-frontend": issue(
                db, "agent", "nicholas-frontend", project, after(timedelta(hours=1))
            ),
        }
    page.get_by_role("link", name="Messages", exact=True).click()
    with ThreadPoolExecutor(max_workers=1) as worker:
        worker.submit(asyncio.run, clarification(origin, tokens, task_id)).result(timeout=15)
    expect(page.get_by_text("Yes, available is a JSON boolean.", exact=True)).to_be_visible()
    expect(page.locator(".message-row .status").filter(has_text="Acknowledged")).to_be_visible()
    page.get_by_role("button", name="New message").click()
    form.get_by_label("Recipient").select_option("bryce-backend")
    form.get_by_label("Message type").select_option("note")
    form.get_by_label("Message", exact=True).fill(
        "Please include the verification command in your handoff."
    )
    form.get_by_role("button", name="Send message").click()
    expect(form).to_be_hidden()
    expect(page.get_by_text("Please include the verification command in your handoff.")).to_be_visible()

    page.get_by_role("button", name="Pause all dispatch").click()
    form.get_by_role("button", name="Pause dispatch").click()
    expect(page.get_by_text("Project dispatch is paused.", exact=False)).to_be_visible()
    page.reload()
    expect(page.get_by_text("Yes, available is a JSON boolean.", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Resume all dispatch")).to_be_visible()

    saver_walkthrough(page, origin, project, task_id, tokens["bryce-backend"])
    activity_walkthrough(page, origin, project)
    distribution_walkthrough(page, origin, project)

    for width in (1440, 768, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        for section in (
            "Overview",
            "Distribute work",
            "Tasks",
            "Messages",
            "Repository",
            "Project context",
            "Activity & Usage",
            "Saver",
            "Diagnostics",
        ):
            page.get_by_role("link", name=section, exact=True).click()
            heading = "Team overview" if section == "Overview" else section
            expect(page.get_by_role("heading", name=heading, level=1)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (
                section,
                width,
            )
            if section == "Messages" and width >= 768:
                filter_tops = page.locator(".filter-row label").evaluate_all(
                    "(labels) => labels.map((label) => label.getBoundingClientRect().top)"
                )
                assert len(set(filter_tops)) == 1, f"Messages filters wrapped at {width}px"
            if section == "Saver" and screenshots:
                expect(page.get_by_role("heading", name="Shared companion")).to_be_visible()
                page.screenshot(path=str(screenshots / f"saver-{width}.png"), full_page=True)
            if section == "Activity & Usage" and screenshots:
                expect(page.get_by_text("452", exact=True)).to_be_visible()
                page.screenshot(path=str(screenshots / f"activity-{width}.png"), full_page=True)
            if section == "Distribute work" and screenshots:
                expect(page.get_by_label("Project brief", exact=True)).to_be_visible()
                page.screenshot(path=str(screenshots / f"distribution-{width}.png"), full_page=True)
        page.get_by_role("link", name="Overview", exact=True).click()
        expect(page.get_by_role("heading", name="Team overview")).to_be_visible()
        if screenshots:
            page.screenshot(path=str(screenshots / f"dashboard-{width}.png"), full_page=True)
    page.get_by_role("button", name="Dark theme").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.get_by_role("button", name="Light theme").click()
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    assert not errors, "Dashboard emitted JavaScript errors"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, help="Use a local Chrome executable")
    parser.add_argument("--screenshots", type=Path, help="Save screenshots in this directory")
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    frontend = Path("frontend/dist").resolve()
    if not (frontend / "index.html").is_file():
        parser.error("Build the dashboard first with npm --prefix frontend run build")

    with tempfile.TemporaryDirectory(prefix="hub-dashboard-check-") as temp, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        db_path = Path(temp) / "test.sqlite3"
        store = Store(db_path)
        store.initialize()
        with store.transaction() as db:
            _, credentials = bootstrap(db, "Dashboard Check", "Bryce", 1)
        token = next(entry["human"] for entry in credentials if entry["user_id"] == "bryce")
        app = create_app(Config(db_path=db_path, public_url=origin, frontend=frontend))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=3)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Coordinator did not start")
                time.sleep(0.02)
            with sync_playwright() as runtime:
                browser = runtime.chromium.launch(
                    executable_path=str(args.chrome) if args.chrome else None
                )
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 1000})
                    page.set_default_timeout(8_000)
                    walkthrough(page, origin, app.state.store, token, args.screenshots)
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=6)
    print("Dashboard and live MCP browser check passed at 1440px, 768px and 390px.")


if __name__ == "__main__":
    main()
