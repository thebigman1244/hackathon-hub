"""Prepare isolated manual trials and report outcomes without calling any model."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

FIXTURES = Path(__file__).resolve().parents[1] / "examples" / "saver-benchmark"
SCENARIOS = ("dispatch", "inbox")
ARMS = {
    "A": {"ponytail": False, "jev": False},
    "B": {"ponytail": True, "jev": False},
    "C": {"ponytail": False, "jev": True},
    "D": {"ponytail": True, "jev": True},
}
ORDERS = ("ABDC", "BCAD", "CDBA", "DACB")
COUNTS = (
    "native_input_tokens",
    "native_cached_input_tokens",
    "native_output_tokens",
    "jev_input_tokens",
    "jev_output_tokens",
    "jev_calls",
    "jev_retries",
    "jev_failed_attempts",
    "rework_turns",
)
COST = "jev_estimated_usd"
METRICS = (*COUNTS, COST, "elapsed_seconds")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=Saver benchmark",
            "-c",
            "user.email=benchmark@example.invalid",
            *args,
        ],
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    ).strip()


def write_once(path: Path, data: dict) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")


def load(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def prepare(root: Path, rounds: int, timeout: int, jev_limit: int) -> dict:
    root = root.resolve()
    root.mkdir()
    (root / "results").mkdir()
    (root / "runs").mkdir()
    (root / "fixtures").mkdir()
    bases = {}
    for scenario in SCENARIOS:
        source = FIXTURES / scenario
        seed = root / "fixtures" / scenario
        seed.mkdir()
        for name in ("task.py", "brief.txt"):
            (seed / name).write_bytes((source / name).read_bytes())
        (root / "fixtures" / f"{scenario}-acceptance.py").write_bytes(
            (source / "acceptance.py").read_bytes()
        )
        git(seed, "init", "-q", "-b", "main")
        git(seed, "add", ".")
        git(seed, "commit", "-qm", "Pin benchmark starting state")
        bases[scenario] = git(seed, "rev-parse", "HEAD")

    runs = []
    for round_no in range(rounds):
        for arm in ORDERS[round_no]:
            for scenario in SCENARIOS:
                run_id = f"{round_no + 1}-{arm}-{scenario}"
                folder = root / "runs" / run_id
                git(
                    root / "fixtures" / scenario,
                    "worktree",
                    "add",
                    "--detach",
                    str(folder),
                    bases[scenario],
                )
                runs.append(
                    {
                        "id": run_id,
                        "scenario": scenario,
                        "arm": arm,
                        "base": bases[scenario],
                        **ARMS[arm],
                    }
                )
    plan = {"version": 1, "timeout_seconds": timeout, "jev_call_limit": jev_limit, "runs": runs}
    write_once(root / "plan.json", plan)
    return plan


def next_trial(root: Path, run_id: str) -> tuple[dict, dict]:
    plan = load(root / "plan.json")
    unfinished = next(
        (run for run in plan["runs"] if not (root / "results" / f"{run['id']}.json").exists()),
        None,
    )
    if unfinished is None or unfinished["id"] != run_id:
        expected = unfinished["id"] if unfinished else "no remaining trials"
        raise ValueError(f"Expected {expected}")
    return plan, unfinished


def start(root: Path, run_id: str, session: str, native_client: str, native_model: str) -> dict:
    plan, run = next_trial(root, run_id)
    root = root.resolve()
    directory = root / "runs" / run_id
    if git(directory, "rev-parse", "HEAD") != run["base"] or git(directory, "status", "--porcelain"):
        raise ValueError("Trial requires its clean, pinned worktree")
    for path in (root / "results").glob("*.started"):
        if load(path)["session"] == session:
            raise ValueError("Use a fresh native session for every trial")
    saved = {
        "started_at": now(),
        "session": session,
        "native_client": native_client,
        "native_model": native_model,
    }
    config = root / "settings.json"
    settings = {"native_client": native_client, "native_model": native_model}
    if not config.exists():
        write_once(config, settings)
    elif load(config) != settings:
        raise ValueError("Keep the native client and model fixed across arms")
    write_once(root / "results" / f"{run_id}.started", saved)
    return {
        **run,
        "cwd": str(directory),
        "brief": str(directory / "brief.txt"),
        "time_limit_seconds": plan["timeout_seconds"],
        "jev_call_limit": plan["jev_call_limit"] if run["jev"] else 0,
    }


def read_telemetry(path: Path | None, jev: bool) -> dict:
    supplied = load(path) if path else {}
    if set(supplied) - {*COUNTS, COST, "native_usage_source", "cache_condition", "ponytail_observed"}:
        raise ValueError("Unknown telemetry field")
    for key in COUNTS:
        if key in supplied and (type(supplied[key]) is not int or supplied[key] < 0):
            raise ValueError(f"{key} must be a nonnegative integer")
    cost = supplied.get(COST, 0)
    if type(cost) not in (float, int) or not math.isfinite(cost) or cost < 0:
        raise ValueError(f"{COST} must be a finite nonnegative number")
    for key in ("native_usage_source", "cache_condition", "ponytail_observed"):
        if key in supplied and (not isinstance(supplied[key], str) or len(supplied[key]) > 500):
            raise ValueError(f"{key} must be short text")
    if any(key.startswith("native_") and key in supplied for key in COUNTS) and not supplied.get(
        "native_usage_source"
    ):
        raise ValueError("Describe the source and exact meaning of any native counters")
    if not jev:
        if any(supplied.get(key, 0) for key in (*COUNTS, COST) if key.startswith("jev_")):
            raise ValueError("This arm has Jev disabled")
        supplied |= {key: 0 for key in (*COUNTS, COST) if key.startswith("jev_")}
    return supplied


def acceptance(root: Path, directory: Path, scenario: str) -> dict:
    test_path = root / "fixtures" / f"{scenario}-acceptance.py"
    try:
        check = subprocess.run(
            [
                sys.executable,
                "-IB",
                "-c",
                "import runpy, sys; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2])",
                str(directory),
                str(test_path),
            ],
            cwd=directory,
            capture_output=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return {"passed": False, "timeout": True}
    return {"passed": check.returncode == 0, "exit_code": check.returncode}


def record(root: Path, run_id: str, outcome: str, telemetry: Path | None) -> dict:
    plan, run = next_trial(root, run_id)
    root = root.resolve()
    started = load(root / "results" / f"{run_id}.started")
    elapsed = (datetime.now(UTC) - datetime.fromisoformat(started["started_at"])).total_seconds()
    attrs = read_telemetry(telemetry, run["jev"])
    checked = acceptance(root, root / "runs" / run_id, run["scenario"])
    within_budget = elapsed <= plan["timeout_seconds"] and (
        not run["jev"] or attrs.get("jev_calls", plan["jev_call_limit"]) <= plan["jev_call_limit"]
    )
    result = {
        **run,
        **started,
        **attrs,
        "outcome": outcome,
        "elapsed_seconds": round(elapsed, 3),
        "acceptance": checked,
        "within_budget": within_budget,
        "accepted": outcome == "complete" and checked["passed"] and within_budget,
    }
    write_once(root / "results" / f"{run_id}.json", result)
    return result


def summarize(rows: list[dict]) -> dict:
    metrics = {}
    for name in METRICS:
        observed = [row[name] for row in rows if name in row]
        metrics[name] = {
            "observations": len(observed),
            "mean": round(mean(observed), 9) if observed else None,
        }
    return {"attempts": len(rows), "accepted": sum(row["accepted"] for row in rows), "metrics": metrics}


def report(root: Path) -> dict:
    plan = load(root / "plan.json")
    rows = [
        load(path) for run in plan["runs"] if (path := root / "results" / f"{run['id']}.json").exists()
    ]
    arms = {}
    for arm in ARMS:
        group = [row for row in rows if row["arm"] == arm]
        arms[arm] = {
            "all": summarize(group),
            "accepted_only": summarize([row for row in group if row["accepted"]]),
        }
    comparisons = {}
    for other in "ABC":
        matched = {(row["id"].split("-")[0], row["scenario"], row["arm"]): row for row in rows}
        pairs = [
            (row, matched[(key[0], key[1], other)])
            for key, row in matched.items()
            if key[2] == "D" and (key[0], key[1], other) in matched
        ]
        comparisons[f"D minus {other}"] = {
            subset: {
                metric: {
                    "matched_trials": len(values),
                    "mean_delta": round(mean(values), 9) if values else None,
                }
                for metric in METRICS
                if (
                    values := [
                        a[metric] - b[metric]
                        for a, b in pairs
                        if metric in a
                        and metric in b
                        and (subset == "all" or a["accepted"] and b["accepted"])
                    ]
                )
                or pairs
            }
            for subset in ("all", "accepted_only")
        }
    return {
        "planned": len(plan["runs"]),
        "observed": len(rows),
        "arms": arms,
        "comparisons": comparisons,
        "context_compaction": "Measured separately with the compact command. Bytes are not tokens.",
    }


def compact(original: Path, packet: Path) -> dict:
    a, b = original.stat().st_size, packet.stat().st_size
    return {
        "original_bytes": a,
        "saver_context_bytes": b,
        "delta_bytes": b - a,
        "native_token_delta": None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    initial = commands.add_parser("prepare")
    initial.add_argument("directory", type=Path)
    initial.add_argument("--rounds", type=int, choices=range(1, 5), default=1)
    initial.add_argument("--seconds", type=int, choices=range(30, 1801), default=240, metavar="30-1800")
    initial.add_argument("--jev-calls", type=int, choices=range(1, 9), default=2)
    begin = commands.add_parser("start")
    begin.add_argument("directory", type=Path)
    begin.add_argument("run")
    for field in ("session", "client", "model"):
        begin.add_argument(f"--{field}", required=True)
    finish = commands.add_parser("record")
    finish.add_argument("directory", type=Path)
    finish.add_argument("run")
    finish.add_argument(
        "--outcome", choices=("complete", "failed", "timeout", "abandoned"), required=True
    )
    finish.add_argument("--telemetry", type=Path)
    commands.add_parser("report").add_argument("directory", type=Path)
    sizes = commands.add_parser("compact")
    sizes.add_argument("original", type=Path)
    sizes.add_argument("packet", type=Path)
    args = parser.parse_args()
    try:
        match args.command:
            case "prepare":
                result = prepare(args.directory, args.rounds, args.seconds, args.jev_calls)
            case "start":
                result = start(args.directory, args.run, args.session, args.client, args.model)
            case "record":
                result = record(args.directory, args.run, args.outcome, args.telemetry)
            case "report":
                result = report(args.directory)
            case "compact":
                result = compact(args.original, args.packet)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
