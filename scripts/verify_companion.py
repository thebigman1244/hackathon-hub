"""Exercise the local companion UI with a disposable database and HTTP fixtures."""

import argparse
import socket
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from playwright.sync_api import Page, expect, sync_playwright

from hub.companion.bridge import Companion, Settings
from hub.companion.ledger import Ledger
from hub.companion.web import create_local

FIXTURE_ACCESS = "local-ui-fixture-code-with-no-production-access"
FIXTURE_EXTENSION = "extension-ui-fixture-token-with-no-production-access"
FIXTURE_PROVIDER = "openrouter-ui-fixture-key-with-no-production-access"
FIXTURE_HUB = "https://hub-ui-fixture.example"


def hub_reply(request: httpx.Request) -> httpx.Response:
    assert str(request.url.copy_with(path="/")) == FIXTURE_HUB + "/"
    assert request.headers["Authorization"] == f"Bearer {FIXTURE_EXTENSION}"
    assert request.url.path in {"/api/extensions/v1/register", "/api/extensions/v1/heartbeat"}
    return httpx.Response(
        200, json={"project_id": "ui-fixture", "project_name": "UI fixture", "enabled": False}
    )


def provider_reply(request: httpx.Request) -> httpx.Response:
    assert request.method == "GET"
    assert request.url.host == "openrouter.ai"
    assert request.headers["Authorization"] == f"Bearer {FIXTURE_PROVIDER}"
    if request.url.path == "/api/v1/models":
        assert request.url.params["output_modalities"] == "decisions"
        return httpx.Response(
            200,
            json={"data": [{"id": "typesafe/jev-1.14", "canonical_slug": "typesafe/jev-1.14-20261014"}]},
        )
    assert request.url.path == "/api/v1/key"
    return httpx.Response(200, json={"data": {"limit_remaining": 1}})


def walkthrough(page: Page, origin: str, screenshots: Path | None) -> None:
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(origin)
    code = page.get_by_label("Control code")
    expect(code).to_have_attribute("type", "password")
    expect(page.get_by_role("heading", name="Pairing and decision settings")).to_have_count(0)
    code.fill("invalid-control-code")
    page.get_by_role("button", name="Unlock", exact=True).click()
    expect(page.get_by_role("alert")).to_be_visible()
    expect(code).to_have_value("")
    code.fill(FIXTURE_ACCESS)
    page.get_by_role("button", name="Unlock", exact=True).click()
    expect(page.get_by_role("heading", name="Pairing and decision settings")).to_be_visible()
    expect(page.get_by_role("button", name="Start", exact=True)).to_be_disabled()
    expect(page.get_by_label("Decision provider")).to_have_value("openrouter")
    expect(page.get_by_label("Pinned model")).to_have_value("typesafe/jev-1.14-20261014")
    page.get_by_label("Decision provider").select_option("typesafe")
    expect(page.get_by_label("TypeSafe API key")).to_be_visible()
    expect(page.get_by_label("Pinned model")).to_have_value("jev-1.14.0")
    page.get_by_label("TypeSafe API key").fill("unused-cross-provider-key")
    page.get_by_label("Decision provider").select_option("openrouter")
    expect(page.get_by_label("OpenRouter API key")).to_have_value("")

    page.get_by_label("Hub URL").fill("https://hub-ui-fixture.example/not-an-origin")
    page.get_by_role("button", name="Save settings").click()
    expect(page.get_by_role("alert")).to_be_visible()
    page.get_by_label("Hub URL").fill(FIXTURE_HUB)
    page.get_by_label("Extension token").fill(FIXTURE_EXTENSION)
    page.get_by_label("OpenRouter API key").fill(FIXTURE_PROVIDER)
    page.get_by_label("Daily calls").fill("6")
    page.get_by_role("button", name="Save settings").click()
    expect(page.get_by_text("Companion settings saved.", exact=True)).to_be_visible()
    expect(page.get_by_label("Extension token")).to_have_value("")
    expect(page.get_by_label("OpenRouter API key")).to_have_value("")
    expect(page.get_by_label("Daily calls")).to_have_value("6")
    page.get_by_role("button", name="Check provider", exact=True).click()
    expect(
        page.get_by_text("Credential check passed without running inference.", exact=True)
    ).to_be_visible()

    page.get_by_role("button", name="Start", exact=True).click()
    expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    expect(page.get_by_text("UI fixture", exact=True)).to_be_visible()
    page.get_by_text("Decision result", exact=True).click()
    expect(page.locator(".saver-answers")).to_contain_text('"noul": 0.97')
    expect(page.get_by_label("Daily calls")).to_be_disabled()
    page.get_by_role("button", name="Pause", exact=True).click()
    expect(page.get_by_role("button", name="Resume", exact=True)).to_be_visible()
    page.get_by_role("button", name="Resume", exact=True).click()
    expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    page.get_by_role("button", name="Stop", exact=True).click()
    expect(page.get_by_role("button", name="Start", exact=True)).to_be_enabled()
    page.get_by_role("button", name="Check Ponytail installation", exact=True).click()
    expect(page.get_by_text("Local installation check finished.", exact=True)).to_be_visible()

    for width in (390, 768, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
        start = page.get_by_role("button", name="Start", exact=True)
        page.keyboard.press("Tab")
        start.focus()
        assert start.evaluate("(element) => getComputedStyle(element).outlineStyle") == "solid"
        page.keyboard.press("Tab")
        expect(page.get_by_role("button", name="Check provider", exact=True)).to_be_focused()
        if screenshots:
            page.screenshot(path=str(screenshots / f"companion-{width}.png"), full_page=True)
    assert not page_errors, "The companion emitted a browser JavaScript error"
    stored = page.evaluate("JSON.stringify([localStorage,sessionStorage,location.href])")
    for credential in (FIXTURE_ACCESS, FIXTURE_EXTENSION, FIXTURE_PROVIDER):
        assert credential not in stored and credential not in page.content()
    page.reload()
    expect(page.get_by_role("heading", name="Pairing and decision settings")).to_be_visible()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, help="Use a local Chrome executable")
    parser.add_argument("--screenshots", type=Path, help="Save screenshots in this directory")
    options = parser.parse_args()
    assets = Path("frontend/dist").resolve()
    if not (assets / "companion.html").is_file():
        parser.error("Build the interfaces first with npm --prefix frontend run build")
    if options.screenshots:
        options.screenshots.mkdir(parents=True, exist_ok=True)

    with (
        tempfile.TemporaryDirectory(prefix="hub-companion-browser-") as temp,
        socket.socket() as listener,
    ):
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        ledger = Ledger(Path(temp) / "ledger.sqlite3")
        fixture_job = {
            "project_id": "ui-fixture",
            "id": "dec_test",
            "task_id": "task_test",
            "attempt_id": "attempt_test",
        }
        ledger.received(FIXTURE_HUB, fixture_job)
        ledger.phase(
            FIXTURE_HUB,
            fixture_job,
            "result_delivered",
            {
                "status": "ok",
                "model": "typesafe/jev-1.14-20261014",
                "provider": "openrouter",
                "answers": {"available": {"type": "noul", "noul": 0.97}},
            },
        )
        companion = Companion(
            ledger,
            Settings(),
            hub_transport=httpx.MockTransport(hub_reply),
            provider_transport=httpx.MockTransport(provider_reply),
        )
        app = create_local(companion, frontend=assets, port=port, access=FIXTURE_ACCESS)
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=3)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Local companion did not start")
                time.sleep(0.02)
            with sync_playwright() as runtime:
                browser = runtime.chromium.launch(
                    executable_path=str(options.chrome) if options.chrome else None
                )
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.set_default_timeout(8000)
                    walkthrough(page, f"http://127.0.0.1:{port}", options.screenshots)
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=15)
    print(
        "Local companion UI passed in Chrome at 390px, 768px, and 1440px using simulated Hub and provider."
    )


if __name__ == "__main__":
    main()
