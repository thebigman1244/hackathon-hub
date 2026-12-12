"""Repository verification and bounded project skill setup."""

import hashlib
import json
import os
import re
import sys
import zipfile
from importlib import metadata
from pathlib import Path

from runtime import SetupError, run, yes


def detect(ctx, name, package=None, pin=None):
    if package:
        try:
            text = metadata.version(package)
            rc = 0
        except metadata.PackageNotFoundError:
            text = ""
            rc = 127
    else:
        rc, text = run(name, "--version")
    version = re.search(r"\b(?:v)?(\d+\.\d+(?:\.\d+){0,2})\b", text)
    if rc or not version:
        ctx.mark(
            name,
            "missing" if rc == 127 else "manual",
            code="not_installed" if rc == 127 else "version_unknown",
        )
        return False
    value = version.group(1)
    if pin and pin != value:
        ctx.mark(name, "outdated", value, "wrong_version")
        return False
    ctx.mark(name, "verified", value)
    return True


def github(url):
    found = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+)/?",
        url,
        re.ASCII | re.I,
    )
    if not found:
        return None
    key = found.group(1).lower().removesuffix(".git")
    return key if all(i and i not in {".", ".."} for i in key.split("/")) else None


UNSAFE_PATH = re.compile(
    r"[\x00-\x1f\x7f]|hhub_|\bsk-|vapi_|://|ghp_|github_pat_|AKIA|eyJ|VENICE_|-----BEGIN ",
    re.IGNORECASE,
)


def path_from_user(raw):
    path = Path(raw).expanduser()
    if (
        not raw
        or not path.is_absolute()
        or len(raw) > 400
        or ".." in path.parts
        or str(path).startswith(("//", "\\\\"))
        or UNSAFE_PATH.search(raw)
    ):
        raise SetupError("Choose a local absolute checkout path without credentials.")
    resolved = path.resolve()
    if (
        resolved in (Path.home().resolve(), Path(path.anchor))
        or len(str(resolved)) > 400
        or UNSAFE_PATH.search(str(resolved))
        or resolved.is_relative_to(Path.home().resolve() / ".hackathon-hub-setup")
    ):
        raise SetupError("Choose a dedicated project folder.")
    return resolved


def workspace(ctx, record):
    if not detect(ctx, "git"):
        print("Install Git from https://git-scm.com/install/ and reopen the terminal.")
        ctx.mark("repository", "manual", code="not_installed")
        return
    url = ctx.profile["repo_url"]
    expected = github(url)
    if not expected or not url.startswith("https://"):
        ctx.mark("repository", "manual", code="invalid_repository" if url else "no_repository")
        print("Ask your coordinator to set the project's https://github.com/OWNER/REPO URL.")
        return
    default = ctx.profile.get("workspace") or record.get("directory", "")
    print(
        f"Project origin {url!r}. Use a private local directory, never a shared or untrusted checkout."
    )
    if UNSAFE_PATH.search(default):
        default = ""
    if default:
        print(f"Suggested folder {default!r}")
    entry = input("Absolute checkout path (Enter for suggestion, - to skip): ").strip() or default
    if entry in ("", "-"):
        ctx.mark("repository", "manual", code="select_workspace")
        return
    target = path_from_user(entry)
    if not yes(
        f"Trust {str(target)!r} for local Git and native-client checks and send this path with the report?\nOnly continue if you trust this checkout, its settings and installed hooks."
    ):
        ctx.mark("repository", "manual", code="trust_required")
        return
    ctx.directory = str(target)
    if not target.exists():
        if not target.parent.is_dir() or not ctx.confirm(
            f"Clone {url!r} into new folder {str(target)!r}? Existing paths are never replaced."
        ):
            ctx.mark("repository", "missing", code="select_workspace")
            print(
                "Choose a clone root or rerun --repair with an unused path under an existing directory."
            )
            return
        rc, effective = run("git", "ls-remote", "--get-url", "--", url)
        if rc or effective != url:
            print(
                "Git URL rewriting would change the clone source. Review your Git settings or select a trusted existing clone."
            )
            ctx.mark("repository", "failed", code="remote_mismatch")
            return
        target.mkdir(mode=0o700, exist_ok=False)
        rc, _ = run(
            "git",
            "-c",
            "protocol.allow=never",
            "-c",
            "protocol.https.allow=always",
            "-c",
            "http.followRedirects=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "clone",
            "--",
            url,
            str(target),
            timeout=120,
        )
        if rc:
            print(
                "Clone failed. Sign in using your own GitHub account, e.g. gh auth login then gh auth setup-git. Inspect any partial folder and select a new path."
            )
            ctx.mark("repository", "failed", code="clone_failed")
            return
        print("Inspect the new repository before enabling local client settings.")
        if not yes("Trust this checkout for Git and native-client checks?"):
            ctx.mark("repository", "manual", code="trust_required")
            return
    if not target.is_dir() or not (target / ".git").exists():
        ctx.mark("repository", "failed", code="select_workspace")
        return
    rc, root = run("git", "-c", "core.fsmonitor=false", "rev-parse", "--show-toplevel", cwd=target)
    code, remote = run("git", "remote", "get-url", "origin", cwd=target)
    push_code, push = run("git", "remote", "get-url", "--push", "--all", "origin", cwd=target)
    if (
        rc
        or code
        or push_code
        or Path(root).resolve() != target
        or github(remote) != expected
        or github(push) != expected
    ):
        print("Origin or checkout root differs. Preserve this directory and select the correct clone.")
        ctx.mark("repository", "failed", code="remote_mismatch")
        return
    ctx.workspace = target
    ctx.mark("repository", "verified")
    print(
        "Work on a separate task branch. Inspect git status before switching. Existing branches are untouched."
    )


def saver_path(ctx):
    folder = ".agents" if ctx.client == "codex" else ".claude"
    dest = ctx.workspace / folder / "skills" / "hackathon-hub-saver" / "SKILL.md"
    if dest.resolve() != dest or dest.is_symlink():
        raise SetupError("Linked skill paths are unsupported.")
    return dest


def installed_digest(dest):
    if not dest.exists():
        return None
    if not dest.is_file() or dest.stat().st_size > 65536 or dest.stat().st_nlink != 1:
        return "conflict"
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def saver(ctx):
    if not ctx.workspace:
        ctx.mark("saver", "manual", code="select_workspace")
        return
    try:
        dest = saver_path(ctx)
    except SetupError:
        ctx.mark("saver", "failed", code="link_conflict")
        return
    with zipfile.ZipFile(sys.argv[0]) as archive:
        skill = archive.read("SKILL.md")
    expected = hashlib.sha256(skill).hexdigest()
    current = installed_digest(dest)
    if current is None and ctx.confirm(
        f"Add project Saver guidance (SHA-256 {expected}) to {str(dest)!r}? No other skill or file will be replaced."
    ):
        dest.parent.mkdir(parents=True, exist_ok=True)
        with saver_path(ctx).open("xb") as stream:
            stream.write(skill)
        current = installed_digest(dest)
        if current == expected:
            ctx.history.setdefault("saver", {})[str(ctx.workspace)] = expected
            ctx.commit()
    if current == expected:
        ctx.mark("saver", "awaiting_activation", expected[:12], "restart_required")
        print(
            "Open a fresh client. Select $hackathon-hub-saver in Codex or /hackathon-hub-saver in Claude."
        )
    elif current:
        ctx.mark("saver", "failed", code="skill_conflict")
        print("A different Saver skill is present. Review it locally. It was preserved.")
    else:
        ctx.mark("saver", "missing", code="not_installed")


def optional(ctx):
    options = ctx.profile["options"]
    pins = ctx.profile["pins"]
    if "saver" in options:
        saver(ctx)
    if "rtk" in options:
        detect(ctx, "rtk", pin=pins["rtk"])
    if "graphify" in options:
        detect(ctx, "graphify", "graphifyy", pins["graphify"])
    if "node" in options or "ponytail" in options:
        detect(ctx, "node")
    if "ponytail" in options:
        directory = input("Optional absolute Ponytail plugin folder (Enter to skip): ").strip()
        if not directory:
            ctx.mark("ponytail", "manual", code="installation_unverified")
            return
        path = path_from_user(directory)
        subdir = ".codex-plugin" if ctx.client == "codex" else ".claude-plugin"
        manifest = path / subdir / "plugin.json"
        if manifest.resolve() != manifest or not manifest.is_file() or manifest.stat().st_size > 65536:
            ctx.mark("ponytail", "manual", code="installation_unverified")
            return
        try:
            data = json.loads(manifest.read_bytes())
            if not isinstance(data, dict) or data.get("name") != "ponytail":
                raise ValueError()
            if data.get("version") == pins["ponytail"]:
                ctx.mark("ponytail", "awaiting_activation", pins["ponytail"], "restart_required")
            else:
                ctx.mark("ponytail", "outdated", code="wrong_version")
        except ValueError:
            ctx.mark("ponytail", "failed", code="installation_unverified")


def rollback_skills(ctx):
    for root, digest in ctx.history.get("saver", {}).items():
        ctx.workspace = path_from_user(root)
        if str(ctx.workspace) != root:
            print("Checkout moved. Skill preserved.")
            continue
        try:
            dest = saver_path(ctx)
        except SetupError:
            print("Linked path detected. Skill preserved.")
            continue
        if installed_digest(dest) != digest:
            print("Missing or changed skill. No file removed.")
        elif (
            ctx.confirm(f"Remove helper-installed Saver skill {str(dest)!r} (digest {digest[:12]})?")
            and installed_digest(saver_path(ctx)) == digest
        ):
            dest.unlink()
    ctx.workspace = None
