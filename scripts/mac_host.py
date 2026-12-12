"""Start the MacBook coordinator in the foreground or as a session-scoped LaunchAgent."""

import argparse
import fcntl
import os
import plistlib
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / "Library/Application Support/Hackathon Hub/Host"
LABEL = "local.hackathon-hub.coordinator"
DOMAIN = f"gui/{os.getuid()}"
SERVICE = f"{DOMAIN}/{LABEL}"
ALLOWED = {
    "HACKATHON_DB",
    "HACKATHON_HOST",
    "HACKATHON_PUBLIC_URL",
    "HACKATHON_PORT",
    "HACKATHON_MAX_TURNS_PER_HOUR",
    "HACKATHON_CLOUDFLARE_URL",
    "HACKATHON_ZEROTIER_URL",
    "HACKATHON_LAN_URL",
    "HUB_VAULT_EXPORT",
    "HUB_VENICE_MASTER_KEY_FILE",
}


def private_file(path: Path) -> str:
    info = path.lstat()
    if (
        not path.is_absolute()
        or path.resolve().is_relative_to(ROOT)
        or not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
        or info.st_size > 16384
    ):
        raise ValueError("Use a private regular file outside the checkout, owned by you, mode 0600")
    return path.read_text(encoding="utf8")


def environment(path: Path):
    settings = {}
    for number, line in enumerate(private_file(path).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key not in ALLOWED or key in settings or not value or not value.isprintable():
            raise ValueError(
                f"Invalid host setting on line {number}. Use one literal KEY=value per line"
            )
        settings[key] = value
    if settings.get("HACKATHON_HOST") != "127.0.0.1" or not settings.get(
        "HACKATHON_PUBLIC_URL", ""
    ).startswith("https://"):
        raise ValueError("Use a loopback listener and an authorized HTTPS origin")
    if not 1 <= int(settings.get("HACKATHON_PORT", "8000")) <= 65535:
        raise ValueError("Invalid port")
    db_path = Path(settings.get("HACKATHON_DB", ""))
    if not db_path.is_absolute() or db_path.is_symlink() or not db_path.is_file():
        raise ValueError("Set an absolute path to an existing live Hub database")
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("SELECT value FROM hub_settings WHERE key='mode'").fetchone() != ("live",):
            raise ValueError("Select the live Hub database")
        if db.execute("SELECT 1 FROM hub_settings WHERE key='recovery_fence'").fetchone():
            raise ValueError("Coordinator fenced. Complete offline recovery before starting.")
        if not db.execute("SELECT 1 FROM projects LIMIT 1").fetchone():
            raise ValueError("No existing projects. Check the selected database.")
    if key_file := settings.pop("HUB_VENICE_MASTER_KEY_FILE", None):
        settings["HUB_VENICE_MASTER_KEY"] = private_file(Path(key_file)).strip()
    for relative in (".venv/bin/python", ".venv/bin/hub", "frontend/dist/index.html"):
        if not (ROOT / relative).is_file():
            raise ValueError("Build the locked environment and dashboard before starting")
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(Path.home()),
        "HACKATHON_FRONTEND": str(ROOT / "frontend/dist"),
        **settings,
    }


def control(*args, quiet=False):
    return subprocess.run(
        ["/bin/launchctl", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL if quiet else None,
        timeout=60,
        check=not quiet,
    ).returncode


def loaded():
    return control("print", SERVICE, quiet=True) == 0


def start(profile: Path):
    if loaded():
        raise ValueError("Coordinator already registered. Check status before restarting.")
    config = {
        "Label": LABEL,
        "ProgramArguments": [
            str(ROOT / ".venv/bin/python"),
            "-I",
            str(Path(__file__).resolve()),
            "foreground",
            "--env",
            str(profile),
        ],
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ExitTimeOut": 45,
        "ThrottleInterval": 30,
        "StandardErrorPath": str(STATE / "service.log"),
    }
    plist = STATE / (LABEL + ".plist")
    if plist.is_symlink() or (STATE / "service.log").is_symlink():
        raise ValueError("Refusing linked service files")
    with plist.open("wb") as stream:
        plistlib.dump(config, stream)
    control("bootstrap", DOMAIN, str(plist))
    print("Registered for this login. Check /api/health before admitting users.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "foreground"])
    parser.add_argument("--env", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getuid() == 0:
        raise ValueError("Use a normal signed-in Mac account")
    os.umask(0o077)
    if args.action == "status":
        print("LaunchAgent registered" if loaded() else "LaunchAgent not registered")
        print("Check the health endpoint separately. Foreground processes are outside launchd control.")
        return
    if args.action == "stop":
        control("bootout", SERVICE)
        print("Stop requested. Confirm shutdown before transferring authority.")
        return
    if not args.env:
        parser.error("Supply --env with the absolute private profile path")
    env = environment(args.env)
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    if STATE.is_symlink() or STATE.stat().st_uid != os.getuid() or STATE.stat().st_mode & 0o077:
        raise ValueError("Use a private, unlinked host state directory")
    if args.action == "foreground":
        os.chdir(ROOT)
        fd = os.open(STATE / "coordinator.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.set_inheritable(fd, True)
        entry = ROOT / ".venv/bin/hub"
        os.execve(entry, [str(entry), "serve"], env)
    if args.action == "restart" and loaded():
        control("bootout", SERVICE)
        until = time.monotonic() + 50
        while loaded() and time.monotonic() < until:
            time.sleep(0.5)
    start(args.env)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Mac coordinator control stopped. {exc}") from None
