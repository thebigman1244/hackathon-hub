"""Start the Hackathon Hub Companion with uv run --locked python -m hub.companion."""

from __future__ import annotations

import argparse
import fcntl
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from .bridge import BridgeError, Companion, Settings
from .ledger import Ledger
from .web import create_local

DEFAULT_DATA = (
    Path.home() / "Library" / "Application Support" / "Hackathon Hub" / "Saver" / "companion.sqlite3"
)


def open_when_ready(server: uvicorn.Server, url: str) -> None:
    for _ in range(100):
        if server.started:
            webbrowser.open(url)
            return
        if server.should_exit:
            return
        time.sleep(0.1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the Hackathon Hub companion on your Mac.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--frontend", type=Path, default=Path("frontend/dist"))
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument(
        "--start", action="store_true", help="Start the outbound bridge using environment credentials."
    )
    arguments = parser.parse_args()
    if not 1024 <= arguments.port <= 65535:
        parser.error("A loopback port from 1024 through 65535 is required.")
    arguments.data.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock = arguments.data.with_suffix(".lock")
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("The companion is already using this ledger.")
        ledger = Ledger(arguments.data)
        try:
            settings = Settings.from_environment(ledger)
            if arguments.start and not (settings.extension_token and settings.key):
                raise BridgeError(
                    422, "Set the extension credential and matching provider key before using --start."
                )
        except (ValidationError, BridgeError):
            parser.error("Invalid companion configuration or missing credentials for --start.")
        companion = Companion(ledger, settings)
        access = secrets.token_urlsafe(20)
        origin = f"http://127.0.0.1:{arguments.port}"
        print(f"Companion control panel: {origin}", flush=True)
        if sys.stdout.isatty():
            print(f"Local unlock code (this run only): {access}", flush=True)
        elif not arguments.start:
            parser.error("Start the launcher in Terminal to see the local unlock code.")

        def quit_companion() -> None:
            server.should_exit = True

        config = uvicorn.Config(
            create_local(
                companion,
                arguments.frontend,
                arguments.port,
                access,
                start=arguments.start,
                on_quit=quit_companion,
            ),
            host="127.0.0.1",
            port=arguments.port,
            proxy_headers=False,
            access_log=False,
            log_level="warning",
            timeout_graceful_shutdown=4,
        )
        server = uvicorn.Server(config)
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                listener.bind(("127.0.0.1", arguments.port))
            except OSError:
                parser.error("That local port is unavailable. Choose a different port.")
            if not arguments.no_browser:
                threading.Thread(target=open_when_ready, args=(server, origin), daemon=True).start()
            server.run(sockets=[listener])
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    main()
