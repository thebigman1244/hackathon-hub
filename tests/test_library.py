import hashlib
import io
import json
import zipfile

import pytest
import test_backend as base

from hub.library import catalog, document, search
from hub.runner import turn_prompt

seeded = base.seeded
team = base.team


def test_every_guide_is_addressable_and_pinned():
    assert len(catalog()) > 100
    for key, (metadata, card, *_) in catalog().items():
        assert search(key, limit=1)["items"][0]["id"] == key
        assert all(card[k] for k in ("when", "steps", "checks", "avoid", "tags"))
        contents = document(card).encode()
        assert hashlib.sha256(contents).hexdigest() == metadata["revision"]
        assert len(contents) == metadata["bytes"]
        assert len(card["when"]) <= 1024 and len(key) <= 64


@pytest.mark.parametrize(
    "query,first",
    [
        ("React Native", "react-native-lists"),
        ("OAuth", "oidc-login-flow"),
        ("monorepo", "project-monorepo"),
        ("docker compose", "project-compose"),
        ("Go", "lang-go"),
        ("C++", "lang-cpp"),
        ("C#", "lang-csharp"),
        ("Next.js", "nextjs-render-boundary"),
        ("demo script", "demo-rehearsal"),
        ("fix a bug", "quality-debug"),
        ("RAG", "retrieval-grounding"),
        ("SQLite WAL", "sqlite-concurrency"),
    ],
)
def test_specific_route(query, first):
    assert search(query, limit=1)["items"][0]["id"] == first


def test_relevant_paths_and_no_false_matches():
    assert (
        search(task={"title": "Go live", "paths": ["src/handlers.rs"]})["items"][0]["id"] == "lang-rust"
    )
    assert not search(task={"title": "Go live"})["items"]
    assert not search(task={"title": "unknownzz"})["items"]
    assert search(task={"title": "work", "paths": ["pkg/handlers.go"]})["items"][0]["id"] == "lang-go"


def test_pagination_and_native_export(team):
    c, _, pid, _ = team
    route = "/api/library"
    params = {"project": pid, "limit": 2}
    first = c.get(route, params=params).raise_for_status().json()
    second = c.get(route, params={**params, "offset": first["next_offset"]}).raise_for_status().json()
    assert len({x["id"] for x in first["items"] + second["items"]}) == 4
    assert "steps" not in json.dumps(first["items"])
    item = first["items"][0]
    path = route + "/" + item["id"]
    assert c.get(path, params={**params, "revision": "wrong"}).status_code == 409
    data = c.get(
        path, params={**params, "revision": item["revision"], "download": "true"}
    ).raise_for_status()
    with zipfile.ZipFile(io.BytesIO(data.content)) as bundle:
        assert bundle.namelist() == [item["id"] + "/SKILL.md"]
        assert hashlib.sha256(bundle.read(bundle.namelist()[0])).hexdigest() == item["revision"]
    assert c.get(route, params={**params, "limit": 13}).status_code == 422
    c.cookies.clear()
    assert c.get(path, params=params).status_code == 401


def test_mcp_resume_and_observed_bytes(team):
    c, _, pid, users = team
    owner = "jayus-reviewer"
    token = users["jayus"]["agent"]
    task = base.create_task(
        c,
        "Fix a FastAPI response",
        owner=owner,
        status="ready",
        objective="x" * 1200,
        paths=["api/route.py"],
    )
    assert "task_resume" in turn_prompt({"task": task})

    def read(tool, **kwargs):
        return base.tool(c, token, tool, kwargs)["structuredContent"]

    kwargs = {"task_id": task["id"]}
    result = read("task_resume", **kwargs)
    assert result["truncated"] == ["objective"]
    assert result["skills"][0]["id"] == "fastapi-response-contract"
    assert "steps" not in result["skills"][0]
    assert read("task_resume", **kwargs, if_digest=result["digest"])["unchanged"]
    metadata = read("skill_search", **kwargs, limit=1)["items"][0]
    assert read("skill_load", skill_id=metadata["id"], revision=metadata["revision"])["checks"]
    assert base.tool(c, token, "skill_load", dict(skill_id=metadata["id"], revision="old"))["isError"]
    assert base.tool(c, token, "task_resume", dict(task_id="not_here"))["isError"]
    read("claim_task", **kwargs)
    changed = read("task_resume", **kwargs, if_digest=result["digest"])
    assert changed["digest"] != result["digest"]
    counters = c.get("/api/metrics", params={"project": pid}).raise_for_status().json()
    assert counters["queue"]["samples"] == 1
    assert counters["guidance_reads"] == 5 and counters["guidance_bytes"] > 0
    assert counters["timed_calls"] >= 7


def test_inventory_report_is_explicit(team):
    c, _, pid, _ = team
    params = {"project": pid}
    data = c.get("/api/skills", params=params).raise_for_status().json()
    assert {"Superpowers", "agent-skills", "Ponytail", "ECC", "RTK", "Caveman", "Graphify"} <= {
        it["name"] for it in data["skills"]
    }
    assert not data["reports"]
    report = {"tool": "Superpowers", "installed": "absent", "active": "active"}
    assert c.put("/api/skills/report", params=params, json=report).status_code == 422
    report["active"] = "unverified"
    result = c.put("/api/skills/report", params=params, json=report).raise_for_status().json()
    assert result["reports"][0]["installed"] == "absent"
