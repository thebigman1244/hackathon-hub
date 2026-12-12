from pathlib import Path

import pytest

from scripts.saver_benchmark import prepare, record, report, start, write_once


def test_benchmark_interleaves_arms_with_isolated_baseline_and_retains_failures(tmp_path):
    root = tmp_path / "benchmark"
    plan = prepare(root, rounds=1, timeout=240, jev_limit=2)
    assert [row["arm"] for row in plan["runs"]] == list("AABBDDCC")
    assert len({row["base"] for row in plan["runs"] if row["scenario"] == "dispatch"}) == 1
    assert {row["scenario"] for row in plan["runs"]} == {"dispatch", "inbox"}

    with pytest.raises(ValueError, match="Expected 1-A-dispatch"):
        start(root, "1-D-dispatch", "wrong-order", "codex", "same-model")

    trial = start(root, "1-A-dispatch", "fresh-first", "codex", "same-model")
    task_path = Path(trial["cwd"]) / "task.py"
    failure = record(root, "1-A-dispatch", "timeout", telemetry=None)
    assert failure["accepted"] is False
    assert failure["acceptance"]["passed"] is False

    with pytest.raises(ValueError, match="fresh native session"):
        start(root, "1-A-inbox", "fresh-first", "codex", "same-model")
    with pytest.raises(ValueError, match="client and model fixed"):
        start(root, "1-A-inbox", "fresh-other", "codex", "different-model")

    trial = start(root, "1-A-inbox", "fresh-second", "codex", "same-model")
    (Path(trial["cwd"]) / "task.py").write_text(
        "def unread_for(messages, participant):\n"
        "    return [x['id'] for x in messages "
        "if x['recipient'] == participant and not x['acknowledged']]\n",
        encoding="utf-8",
    )
    telemetry = tmp_path / "counters.json"
    write_once(
        telemetry, {"native_input_tokens": 100, "native_usage_source": "fixture usage with cache"}
    )
    success = record(root, "1-A-inbox", "complete", telemetry)
    assert success["accepted"] is True
    assert "native_output_tokens" not in success
    assert task_path.read_text().count("cursor + 1") == 1

    stats = report(root)["arms"]["A"]
    assert stats["all"]["attempts"] == 2
    assert stats["all"]["accepted"] == 1
    assert stats["accepted_only"]["attempts"] == 1
    assert stats["all"]["metrics"]["native_input_tokens"]["observations"] == 1
    assert stats["all"]["metrics"]["native_output_tokens"]["mean"] is None
