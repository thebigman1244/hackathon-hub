"""Only local user-selected scopes. No command, path or operation is accepted from a Hub job."""

import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit


class SetupError(ValueError):
    """Safe operator-facing diagnostics only."""


class CredentialRejected(SetupError):
    """The Hub refused this bearer credential."""


def yes(question):
    return input(f"{question}\nType yes to continue: ").strip() == "yes"


def origin(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        and not (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"))
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or not value.isascii()
        or not re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", parsed.netloc)
        or re.search(r"[\s\\%#?\x00-\x1f]", value)
    ):
        raise SetupError("Use the exact HTTPS Hub origin, or HTTP on loopback.")
    if parsed.port == 0:
        raise SetupError("Use a valid Hub port.")
    return value.rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        raise SetupError("A redirect was refused. Check the original Hub address.")


def send(hub, route, token=None, data=None, protocol=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = "application/json"
    if protocol:
        headers["MCP-Protocol-Version"] = protocol
    req = urllib.request.Request(
        hub + route, data=json.dumps(data).encode() if data is not None else None, headers=headers
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
            req, timeout=15
        ) as reply:
            raw = reply.read(2_000_001)
            if len(raw) > 2_000_000:
                raise SetupError("Hub response too large. Check your server version.")
            if not raw and reply.status in (202, 204):
                return {}
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise SetupError("Unexpected response. Confirm your Hub origin.")
            return result
    except urllib.error.HTTPError as exc:
        advice = {
            401: "Expired, invalid or revoked credentials. Pair again in Setup.",
            403: "Access refused. Confirm project and device ownership in Setup.",
            409: "Setup changed. Refresh Setup before retrying.",
            429: "Rate limit reached. Wait one minute before retrying.",
        }
        error = CredentialRejected if exc.code == 401 else SetupError
        raise error(
            advice.get(exc.code, f"Hub HTTP {exc.code}. Check the helper version and Hub status.")
        ) from None
    except (OSError, ValueError):
        raise SetupError(
            "Cannot reach the Hub. Check the address, TLS and network, then retry."
        ) from None


def dpapi(data, decrypt=False):
    """Protect Windows state with profile-scoped DPAPI. Never fall back to plaintext."""
    if os.name != "nt":
        return data

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("pointer", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    target = Blob()
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise SetupError("Windows could not access the current user's protected setup record.")
    try:
        return ctypes.string_at(target.pointer, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.pointer))


def local_path(hub, device):
    root = Path.home().resolve() / ".hackathon-hub-setup"
    root.mkdir(mode=0o700, exist_ok=True)
    if (
        root.resolve() != root
        or root.is_symlink()
        or (os.name != "nt" and (root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077))
    ):
        raise SetupError(
            "Use a private, non-linked ~/.hackathon-hub-setup directory with permissions 0700."
        )
    name = hashlib.sha256((hub + "\n" + device).encode()).hexdigest()
    return root / (name + ".device")


def load(path):
    if path.is_symlink() or path.resolve() != path:
        raise SetupError("Refusing a linked device file.")
    if not path.exists():
        return None
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_size > 65536
        or (os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077))
    ):
        raise SetupError("Refusing an unsafe device file. Review owner and permissions (0600).")
    return json.loads(dpapi(path.read_bytes(), True))


@contextmanager
def unchanged(path, previous):
    """Serialize compare-and-replace across helper invocations, including rollback."""
    lock = path.parent / ".write.lock"
    if lock.is_symlink() or lock.resolve() != lock:
        raise SetupError("Refusing a linked device lock.")
    with lock.open("a+b") as guard:
        try:
            if os.name == "nt":
                import msvcrt

                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SetupError("Device storage busy. Close other helpers and recheck.") from None
        if load(path) != previous:
            raise SetupError("Device configuration changed concurrently. Recheck this device.")
        yield


def save(path, record, previous):
    data = dpapi(json.dumps(record).encode())
    if len(data) > 65536:
        raise SetupError("Device record full. Review rollback history and create a new device.")
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        with unchanged(path, previous):
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def executable(name):
    if name not in ("git", "gh", "codex", "claude", "rtk", "node", "graphify"):
        raise SetupError("Unsupported local program.")
    dirs = [d for d in os.get_exec_path() if os.path.isabs(d)]
    binary = shutil.which(name, path=os.pathsep.join(dirs)) if dirs else None
    if (
        not binary
        or not Path(binary).is_absolute()
        or Path(binary).parent not in [Path(d) for d in dirs]
    ):
        return None
    if os.name == "nt" and Path(binary).suffix.lower() not in (".exe", ".com"):
        return None
    return binary


def environment(extra_env):
    env = {
        k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "HACKATHON_", "HUB_"))
    }
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_ALLOW_PROTOCOL="https:ssh")
    env.update(extra_env or {})
    return env


def run(*args, cwd=None, extra_env=None, timeout=15):
    binary = executable(args[0])
    if not binary:
        return 127, ""
    try:
        result = subprocess.run(
            [binary, *args[1:]],
            cwd=cwd or Path.home(),
            env=environment(extra_env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return result.returncode, result.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 126, ""
