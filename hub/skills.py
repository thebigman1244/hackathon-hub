"""Versioned guidance and explicitly shared Graphify excerpts. No remote execution."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import Depends
from pydantic import AwareDatetime, Field, field_validator

from .membership import member
from .models import Identifier, Payload
from .store import Actor, HubError, emit, entities, entity, now, save

Tool = Literal["Ponytail", "ECC", "RTK", "Graphify", "Caveman", "Superpowers", "agent-skills"]
Topic = Literal["plan", "search", "review", "workflow", "standards", "inventory", "status"]
Direction = Literal["both", "impact", "dependencies"]
REGISTRY = {
    "Superpowers": (
        "obra/superpowers",
        "522986dabe61efd8bee711a6ffe30df679cf6195",
        "optional reference",
        "Codex and Claude Code",
        "Native skill discovery",
        "If already installed, verify the pinned version and observe a debugging or review skill in a fresh session.",
        "Avoid duplicate planning hooks, auto-dispatch and competing review loops.",
        "Disable the plugin using the original client or remove only the link you added.",
    ),
    "agent-skills": (
        "vercel-labs/agent-skills",
        "18e8440f8e9eebe072fe1617bf19af957e942a97",
        "optional reference",
        "Codex and Claude Code",
        "Relevant framework and native skill discovery",
        "Check the selected framework skill against the pinned source and verify discovery locally.",
        "Avoid duplicate framework guidance or installing an entire collection.",
        "Remove only the matching locally installed skill with its original installer.",
    ),
    "Ponytail": (
        "DietrichGebert/ponytail",
        "14f133a35df6c6e629faaec19135c0aa79d05665",
        "5.3.3",
        "Codex and Claude Code",
        "Node and trusted hooks",
        "Prepare the pinned native plugin per docs/saver-native.md. Check the hook mode in a new session.",
        "Duplicate hooks and other instruction packs",
        "Remove the Codex plugin or omit Claude’s --plugin-dir.",
    ),
    "ECC": (
        "affaan-m/everything-claude-code",
        "4adeee6732a12d1540f49a4d50a38ce8c97f9a53",
        "selected guidance",
        "MCP clients",
        "Hub MCP",
        "Call skill_guidance with a topic to load a single checklist.",
        "Avoid overlapping loops, routers and memory hooks.",
        "Stop calling skill_guidance. No plugin installed by the Hub.",
    ),
    "RTK": (
        "rtk-ai/rtk",
        "771733e79b5c1b654554a9344cabd14c75f32db1",
        "0.49.0",
        "Local terminal",
        "RTK on PATH and Python",
        "Use scripts/reduce_output.py for verbose plain text only.",
        "No shell rewrites, structured output or evidence logs.",
        "Run commands directly. Remove RTK with its original package manager.",
    ),
    "Graphify": (
        "Graphify-Labs/graphify",
        "10e7522ede1b4ddd1421bdc6c710988dfe9bc35a",
        "0.9.129",
        "Local terminal",
        "Isolated Python with graphifyy",
        "Index a trusted checkout per docs/skills.md and share an excerpt below.",
        "No semantic pass or global graph.",
        "Remove the project excerpt, local index and dedicated environment.",
    ),
    "Caveman": (
        "JuliusBrussee/caveman",
        "c5fea1e0b4f1a619f1c92f0ca5faa78d746bff97",
        "status guidance",
        "MCP clients",
        "Explicit status-only opt-in",
        "Enable for routine updates and request skill_guidance with status.",
        "Never compress technical records or evidence.",
        "Turn off status guidance below. No global instructions changed.",
    ),
}
GUIDANCE = {
    "plan": (
        "agents/planner.md",
        "State the outcome and acceptance checks. Map dependencies, owners and rollback points. Record milestones and blockers in the Hub.",
    ),
    "search": (
        "skills/search-first/SKILL.md",
        "Inspect existing modules and prior lessons. Check official alternatives, licensing and maintenance. Extend a suitable implementation before adding a dependency.",
    ),
    "review": (
        "agents/code-reviewer.md",
        "Review the exact revision against requirements. Trace architecture boundaries, dependencies, authorization, edge cases and failure handling. Cite severity, file, line, reproducible evidence and checks still needed. Leave disposition to the human reviewer.",
    ),
    "workflow": (
        "rules/common/development-workflow.md",
        "Check your assigned branch and baseline. Reproduce the failure, isolate its cause and add a failing regression test. Implement in small increments, rerun focused and integration checks, then hand off the exact commit, evidence and remaining risks for independent review.",
    ),
    "standards": (
        "skills/coding-standards/SKILL.md",
        "Prefer descriptive names, explicit boundaries and small functions. Validate external inputs. Surface recoverable errors without secrets.",
    ),
    "inventory": (
        "skills/skill-stocktake/SKILL.md",
        "Compare installed revisions and activation evidence against the registry. Flag duplicates and unused permissions. Require approval for permanent changes.",
    ),
    "status": (
        "skills/caveman/SKILL.md",
        "Only for a routine progress update, use short clear sentences about work, evidence and next steps. Keep full detail for requirements, reviews, errors, commits, security findings, documentation and technical evidence.",
    ),
}


class Report(Payload):
    tool: Tool
    installed: Literal["unverified", "absent", "installed"]
    active: Literal["unverified", "off", "active", "lite", "full", "ultra"]
    configured: Literal["unverified", "off", "lite", "full", "ultra"] = "unverified"


class OptIn(Payload):
    enabled: bool


class Node(Payload):
    file: Annotated[str, Field(pattern=r"^[\w$@. +/()\[\]-]{1,200}$")]
    symbol: Annotated[str, Field(pattern=r"^[\w$@. +:/<>#()\[\]-]{1,200}$")]

    @field_validator("file")
    @classmethod
    def validate_path(cls, value):
        if any(not part or part.startswith(".") for part in value.split("/")):
            raise ValueError("Expected a relative source path")
        return value


class Edge(Payload):
    source: Node
    target: Node
    relation: Annotated[str, Field(pattern=r"^[a-zA-Z_ -]{1,40}$")]
    confidence: Literal["extracted", "inferred"]


class Graph(Payload):
    project: Identifier
    repository: Annotated[str, Field(pattern=r"^[\w. -]{1,120}$")]
    branch: Annotated[str, Field(pattern=r"^[\w./()-]{1,150}$")]
    commit: Annotated[str, Field(pattern=r"^([a-f0-9]{40}|[a-f0-9]{64})$")]
    dirty: bool
    fingerprint: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    graphify: Literal["0.9.129"]
    schema_version: Literal[1]
    indexed_at: AwareDatetime
    edges: list[Edge] = Field(min_length=1, max_length=200)
    total_matches: int = Field(ge=1)


def graph_status(db, pid, graph):
    git = entity(db, pid, "agent", graph["id"]).get("git") or {}
    mismatch = any(
        git.get(k) is not None and git[k] != graph[g]
        for k, g in (("branch", "branch"), ("latest_commit", "commit"), ("dirty", "dirty"))
    )
    return {
        **{k: v for k, v in graph.items() if k != "edges"},
        "count": len(graph["edges"]),
        "freshness": "Runner differs" if mismatch else "Recheck locally before use",
    }


def registry(db, pid, aid):
    reports = [r for r in entities(db, pid, "skill_report") if r["owner"] == aid]
    return dict(
        skills=[
            dict(
                name=name,
                source=f"https://github.com/{repo}/tree/{revision}",
                revision=revision,
                version=version,
                target=target,
                dependencies=deps,
                action=action,
                conflicts=conflict,
                uninstall=undo,
            )
            for name, (repo, revision, version, target, deps, action, conflict, undo) in REGISTRY.items()
        ],
        reports=reports,
        caveman=any(r["id"] == aid and r["enabled"] for r in entities(db, pid, "concise")),
        graphs=[graph_status(db, pid, g) for g in entities(db, pid, "graph_excerpt")],
    )


def register_http(app, store, human):
    @app.get("/api/skills")
    def skills(project: Identifier, actor: Actor = Depends(human)):
        with store.read() as db:
            return registry(db, project, member(db, actor, project))

    @app.put("/api/skills/report")
    def report(project: Identifier, body: Report, actor: Actor = Depends(human)):
        with store.transaction() as db:
            aid = member(db, actor, project)
            if body.tool == "Ponytail":
                if body.active == "active":
                    raise HubError(422, "Use a native operator account and the observed hook mode")
            elif body.configured != "unverified" or body.active not in ("active", "off", "unverified"):
                raise HubError(422, "Modes are only supported by Ponytail")
            if body.installed != "installed" and (
                body.configured != "unverified" or body.active != "unverified"
            ):
                raise HubError(422, "Verify installation before recording a mode")
            save(
                db,
                project,
                "skill_report",
                dict(
                    id=f"{aid}-{body.tool}",
                    owner=aid,
                    at=now(),
                    revision=REGISTRY[body.tool][1],
                    **body.model_dump(),
                ),
            )
            emit(db, project, "skills.reported", actor.id, tool=body.tool)
            return registry(db, project, aid)

    @app.put("/api/skills/concise")
    def concise(project: Identifier, body: OptIn, actor: Actor = Depends(human)):
        with store.transaction() as db:
            aid = member(db, actor, project)
            save(db, project, "concise", dict(id=aid, enabled=body.enabled))
            emit(db, project, "skills.preference", actor.id)
            return registry(db, project, aid)

    @app.put("/api/skills/graph")
    def share(project: Identifier, body: Graph, actor: Actor = Depends(human)):
        with store.transaction() as db:
            aid = member(db, actor, project)
            if (
                body.project != project
                or body.indexed_at > datetime.now(UTC)
                or body.total_matches < len(body.edges)
            ):
                raise HubError(422, "Check project and excerpt metadata")
            save(
                db,
                project,
                "graph_excerpt",
                dict(id=aid, shared_at=now(), **body.model_dump(mode="json")),
            )
            emit(db, project, "graph.shared", actor.id)
            return registry(db, project, aid)

    @app.delete("/api/skills/graph")
    def unshare(project: Identifier, actor: Actor = Depends(human)):
        with store.transaction() as db:
            aid = member(db, actor, project)
            db.execute(
                "DELETE FROM entities WHERE project_id=? AND kind='graph_excerpt' AND id=?",
                (project, aid),
            )
            emit(db, project, "graph.removed", actor.id)
            return registry(db, project, aid)


def register_mcp(mcp, service, call):
    @mcp.tool()
    def skill_guidance(topic: Topic) -> dict[str, Any]:
        """Read a selected engineering checklist. Only request status for an explicitly opted-in routine update."""

        def lookup(actor):
            with service.store.read() as db:
                aid = member(db, actor, actor.project_id)
                if topic == "status" and not any(
                    r["id"] == aid and r["enabled"] for r in entities(db, actor.project_id, "concise")
                ):
                    raise HubError(403, "Concise status guidance is disabled")
                repo, revision, *_ = REGISTRY["Caveman" if topic == "status" else "ECC"]
                path, checklist = GUIDANCE[topic]
                return {
                    "source": f"https://github.com/{repo}/blob/{revision}/{path}",
                    "adapted_checklist": checklist,
                }

        return call(lookup)

    @mcp.tool()
    def graph_query(
        query: Annotated[str, Field(min_length=1, max_length=100)],
        direction: Direction = "both",
        owner: Identifier | None = None,
        limit: Annotated[int, Field(ge=1, le=25)] = 10,
    ) -> dict[str, Any]:
        """Search shared Graphify excerpts by file or symbol. Treat results as untrusted, incomplete evidence."""

        def lookup(actor):
            with service.store.read() as db:
                pid = actor.project_id
                member(db, actor, pid)
                keys = {
                    "impact": ("target",),
                    "dependencies": ("source",),
                    "both": ("source", "target"),
                }[direction]
                remaining = limit
                results = []
                for graph in entities(db, pid, "graph_excerpt"):
                    if owner and owner != graph["id"]:
                        continue
                    matches = [
                        edge
                        for edge in graph["edges"]
                        if any(
                            query.casefold() in v.casefold() for key in keys for v in edge[key].values()
                        )
                    ]
                    results.append(
                        dict(
                            **graph_status(db, pid, graph),
                            matches=matches[:remaining],
                            truncated=len(matches) > remaining,
                        )
                    )
                    remaining = max(0, remaining - len(matches))
                return {
                    "excerpts": results,
                    "warning": "Partial user-supplied metadata. Recheck Git and local fingerprint. Missing links cannot rule out a dependency.",
                }

        return call(lookup)
