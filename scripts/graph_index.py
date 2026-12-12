"""Build a local Graphify AST index or export a bounded excerpt to the project dashboard."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

GRAPHIFY = "0.9.129"
SOURCE = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".rs",
    ".go",
    ".java",
    ".cpp",
    ".c",
    ".h",
    ".swift",
    ".rb",
}
SAFE_NAME = re.compile(r"[\w$@. +:/<>#()\[\]-]{1,200}")


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), "-c", "core.fsmonitor=false", *args], timeout=60
    )


def snapshot(root, project):
    if Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
        raise ValueError("Select a trusted checkout root")
    commit = git(root, "rev-parse", "HEAD").decode().strip()
    branch = git(root, "branch", "--show-current").decode().strip() or "(detached)"
    changes = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    fingerprint = hashlib.sha256(changes)
    fingerprint.update(git(root, "ls-files", "-s", "-z"))
    for change in changes.split(b"\0"):
        if not change:
            continue
        path = root / os.fsdecode(change[3:])
        if not path.resolve().is_relative_to(root) or path.is_symlink():
            raise ValueError("Exclude symlinks before indexing")
        if path.is_file():
            with path.open("rb") as source:
                fingerprint.update(hashlib.file_digest(source, "sha256").digest())
        elif path.exists():
            raise ValueError("Nested repositories are unsupported")
    return dict(
        project=project,
        repository=root.name,
        commit=commit,
        branch=branch,
        dirty=bool(changes),
        fingerprint=fingerprint.hexdigest(),
        graphify=GRAPHIFY,
        schema_version=1,
    )


def index(root):
    if version("graphifyy") != GRAPHIFY:
        raise ValueError("Use the Graphify revision in docs/skills.md")
    from graphify.extract import extract

    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp) / "src"
        staged.mkdir()
        paths = {}
        size = 0
        for name in git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(
            b"\0"
        ):
            relative = Path(os.fsdecode(name))
            path = root / relative
            if path.suffix not in SOURCE or not path.is_file() or path.resolve() != path:
                continue
            if any(
                part.startswith(".") or part in ("node_modules", "dist", "build", "vendor")
                for part in relative.parts
            ):
                continue
            if not re.fullmatch(r"[\w$@. +/()\[\]-]{1,200}", relative.as_posix()):
                continue
            size += path.stat().st_size
            if size > 64_000_000 or len(paths) >= 5000:
                raise ValueError("Checkout too large for this local index")
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
            paths[relative.as_posix()] = target
        if not paths:
            raise ValueError("No supported source files")
        result = extract(list(paths.values()), cache_root=Path(tmp), root=staged, parallel=False)
        nodes = {}
        for node in result["nodes"]:
            file, label = node.get("source_file"), str(node.get("label") or "")
            if file in paths and SAFE_NAME.fullmatch(label):
                nodes[node["id"]] = dict(file=file, symbol=label)
        for edge in result["edges"]:
            source, target = nodes.get(edge["source"]), nodes.get(edge["target"])
            relation = str(edge.get("relation", "related"))
            if source and target and re.fullmatch(r"[a-zA-Z_ -]{1,40}", relation):
                yield dict(
                    source=source,
                    target=target,
                    relation=relation,
                    confidence="extracted" if edge.get("confidence") == "EXTRACTED" else "inferred",
                )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", type=Path, required=True)
    cli.add_argument("--project", required=True)
    cli.add_argument(
        "--query", help="Export matching file or symbol relationships instead of rebuilding"
    )
    cli.add_argument("--direction", choices=["both", "dependencies", "impact"], default="both")
    cli.add_argument("--limit", type=int, choices=range(1, 201), default=30, metavar="1-200")
    args = cli.parse_args()
    root = args.repo.expanduser().resolve(strict=True)
    if args.query is not None and not (1 <= len(args.query.strip()) <= 100):
        cli.error("Use a symbol or relative file query between 1 and 100 characters")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", args.project):
        cli.error("Invalid Hub project ID")
    state = snapshot(root, args.project)
    if not re.fullmatch(r"[\w. -]{1,120}", root.name) or not re.fullmatch(
        r"[\w./()-]{1,150}", state["branch"]
    ):
        cli.error("Unsupported repository or branch name")
    private = Path(git(root, "rev-parse", "--absolute-git-dir").decode().strip())
    path = private / ("hub-graph-" + args.project + ".json")
    if args.query is None:
        edges = list(index(root))
        if state != snapshot(root, args.project):
            cli.error("Checkout changed during indexing. Try again")
        with tempfile.NamedTemporaryFile(mode="w", dir=private, delete=False) as staging:
            json.dump(dict(**state, indexed_at=datetime.now(UTC).isoformat(), edges=edges), staging)
        os.replace(staging.name, path)
        print(f"Indexed {len(edges)} relationships locally at {path}")
        return
    if path.is_symlink() or not path.is_file():
        cli.error("Build a local graph first")
    graph = json.loads(path.read_text())
    if any(graph[key] != value for key, value in state.items()):
        cli.error("Stale graph. Rebuild before querying")
    keys = {"both": ("source", "target"), "dependencies": ("source",), "impact": ("target",)}[
        args.direction
    ]
    matches = [
        edge
        for edge in graph["edges"]
        if any(args.query.casefold() in value.casefold() for k in keys for value in edge[k].values())
    ]
    graph.update(edges=matches[: args.limit], total_matches=len(matches))
    while len(json.dumps(graph).encode()) > 220000:
        graph["edges"].pop()
    print(json.dumps(graph))


if __name__ == "__main__":
    main()
