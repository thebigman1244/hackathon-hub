"""Prepare the reviewed Ponytail plugin and install or remove the project saver skill."""

from __future__ import annotations

import argparse
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "guidance/hackathon-hub-saver/SKILL.md"
MARKETPLACE = "hackathon-hub-ponytail"
UPSTREAM = "https://github.com/DietrichGebert/ponytail.git"
REVISION = "14f133a35df6c6e629faaec19135c0aa79d05665"
VERSION = "5.3.3"
ARCHIVE_PATHS = (
    "LICENSE",
    ".codex-plugin/plugin.json",
    ".claude-plugin/plugin.json",
    "assets/codex-icon.png",
    "assets/logo.png",
    "hooks/claude-codex-hooks.json",
    "hooks/ponytail-activate.js",
    "hooks/ponytail-config.js",
    "hooks/ponytail-instructions.js",
    "hooks/ponytail-map.js",
    "hooks/ponytail-mode-tracker.js",
    "hooks/ponytail-runtime.js",
    "hooks/ponytail-statusline.ps1",
    "hooks/ponytail-statusline.sh",
    "hooks/ponytail-subagent.js",
    "skills",
)


def git(repo: Path, *args: str) -> str:
    output = subprocess.check_output(
        ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *args],
        text=True,
        timeout=120,
    )
    return output.strip()


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_marketplace(staging: Path) -> None:
    write_json(
        staging / ".agents/plugins/marketplace.json",
        {
            "name": MARKETPLACE,
            "plugins": [
                {
                    "name": "ponytail",
                    "source": {"source": "local", "path": "./ponytail"},
                    "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                    "category": "Productivity",
                }
            ],
        },
    )


def prepare_ponytail(destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new destination so an existing plugin checkout stays intact.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".ponytail-prepare-") as temp:
        work = Path(temp)
        checkout = work / "upstream"
        checkout.mkdir()
        git(checkout, "init", "--bare", "--quiet")
        git(checkout, "fetch", "--quiet", "--no-tags", "--depth=1", UPSTREAM, REVISION)
        if git(checkout, "rev-parse", "FETCH_HEAD^{commit}") != REVISION:
            raise ValueError("Ponytail did not resolve to the reviewed revision.")
        archive = work / "ponytail.tar"
        git(checkout, "archive", "--format=tar", "--output", str(archive), REVISION, *ARCHIVE_PATHS)

        staging = work / "marketplace"
        plugin = staging / "ponytail"
        plugin.mkdir(parents=True)
        with tarfile.open(archive, "r:") as stream:
            files = stream.getmembers()
            if any(not (entry.isfile() or entry.isdir()) for entry in files):
                raise ValueError("The reviewed package must contain only regular files and directories.")
            stream.extractall(plugin, members=files, filter="data")

        codex_manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_text())
        claude_manifest_path = plugin / ".claude-plugin/plugin.json"
        claude_manifest = json.loads(claude_manifest_path.read_text())
        if any(manifest.get("version") != VERSION for manifest in (codex_manifest, claude_manifest)):
            raise ValueError("Ponytail manifests did not match the reviewed version.")

        # Keep the upstream guidance hooks. Leave the optional Band module, ledger, and webhook out.
        claude_manifest["hooks"] = "./hooks/claude-codex-hooks.json"
        claude_manifest.pop("types", None)
        claude_manifest.pop("userConfig", None)
        write_json(claude_manifest_path, claude_manifest)
        write_marketplace(staging)
        write_json(
            staging / "source.json", {"repository": UPSTREAM, "revision": REVISION, "version": VERSION}
        )
        staging.rename(destination)


def skill_path(project: Path, client: str) -> Path:
    checkout = Path(git(project, "rev-parse", "--show-toplevel")).resolve(strict=True)
    if project != checkout:
        raise ValueError("Select the root of the project checkout.")
    directory = ".agents" if client == "codex" else ".claude"
    relative = Path(directory) / "skills/hackathon-hub-saver/SKILL.md"
    candidate = checkout / relative
    if candidate.resolve() != candidate:
        raise ValueError("The saver skill path cannot use symbolic links.")
    return candidate


def install_skill(destination: Path) -> None:
    if destination.exists():
        if destination.read_bytes() == SKILL.read_bytes():
            return
        raise ValueError("A different saver skill is already installed. Its contents were preserved.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as target:
        target.write(SKILL.read_bytes())


def remove_skill(destination: Path) -> None:
    if not destination.exists():
        return
    if destination.read_bytes() != SKILL.read_bytes():
        raise ValueError("This saver skill differs from the shipped copy. Its contents were preserved.")
    destination.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare-ponytail", help="Fetch and prepare the exact reviewed plugin")
    prepare.add_argument("--destination", type=Path, default=ROOT / "data/ponytail")
    for name in ("install-skill", "remove-skill"):
        skill = commands.add_parser(name)
        skill.add_argument("--project", type=Path, required=True)
        skill.add_argument("--client", choices=("codex", "claude"), required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare-ponytail":
            output = args.destination.expanduser().absolute()
            prepare_ponytail(output)
            print(f"Prepared Ponytail {VERSION} ({REVISION}) at {output}")
        else:
            output = skill_path(args.project.expanduser().resolve(strict=True), args.client)
            if args.command == "install-skill":
                install_skill(output)
                print(f"Saver skill available at {output}")
            else:
                remove_skill(output)
                print(f"Saver skill absent at {output}")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
