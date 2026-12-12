"""Offline routing smoke test. Run with python -m scripts.measure_guidance."""

import json
from pathlib import Path

from hub.library import catalog, search


def main():
    path = Path(__file__).resolve().parents[1] / "examples/sentinel-benchmark/manifest.json"
    cases = json.loads(path.read_text())["local_routes"]
    sizes = []
    failures = []
    for query, expected in cases:
        rows = search(query, limit=1)["items"]
        if not rows or rows[0]["id"] != expected:
            failures.append(query)
        else:
            sizes.append(rows[0]["bytes"])
    print(
        json.dumps(
            dict(
                guides=len(catalog()),
                cases=len(cases),
                failed=failures,
                all_guide_bytes=sum(row[0]["bytes"] for row in catalog().values()),
                selected_guide_bytes=sizes,
            ),
            indent=2,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
