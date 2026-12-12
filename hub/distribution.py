import hashlib
import json
import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator

from .capacity import unavailable
from .coordination import create_task, project_scope, summarize_agents
from .membership import JAYUS
from .models import Identifier, Payload, Short, TaskCreate, WorkPlan
from .store import Actor, HubError, Store, entity, redact, save

Brief = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Objective = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Scope = Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)]
Criteria = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


Strategy = Literal["features", "layers", "hybrid"]


class DistributionPreview(Payload):
    strategy: Strategy = "layers"
    brief: Brief
    agent_ids: list[Identifier] = Field(min_length=1, max_length=12)

    @field_validator("agent_ids")
    @classmethod
    def unique_agents(cls, agent_ids: list[str]) -> list[str]:
        if len(agent_ids) != len(set(agent_ids)):
            raise ValueError("Select each participant once")
        return agent_ids


class DistributionTask(WorkPlan):
    after: list[Annotated[int, Field(strict=True, ge=0, le=23)]] = Field(
        default_factory=list, max_length=23
    )
    branch: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] = ""
    owner: Identifier
    title: Short
    objective: Objective
    scope: Scope = ""
    acceptance_criteria: Criteria = ""


class DistributionSubmit(Payload):
    strategy: Strategy = "layers"
    brief: Brief
    tasks: list[DistributionTask] = Field(min_length=1, max_length=24)
    request_id: Identifier

    @field_validator("tasks")
    @classmethod
    def validate_drafts(cls, tasks: list[DistributionTask]) -> list[DistributionTask]:
        if len(tasks) != len({(task.owner, task.title, task.objective) for task in tasks}):
            raise ValueError("Remove duplicate assignments")
        for task in tasks:
            if len(task.after) != len(set(task.after)) or any(i >= len(tasks) for i in task.after):
                raise ValueError("Choose distinct drafts in this distribution")
            if len(task.after) + len(task.dependencies) > 50:
                raise ValueError("Choose at most 50 dependencies per task")
        return tasks


@dataclass(frozen=True)
class Role:
    label: str
    team: re.Pattern
    briefs: re.Pattern
    scope: str
    criteria: str


def words(pattern: str) -> re.Pattern:
    return re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE)


ROLES = (
    Role(
        "Backend",
        words(r"back[ -]?end|server[ -]?side|data engineering|persistence|full[ -]?stack"),
        words(
            r"back[ -]?end|server(?:[ -]side)?|apis?|endpoints?|database|schema|migrations?|"
            r"persist(?:ence|ing)?|authentication|authorization|oauth|credentials? verification|"
            r"session (?:storage|management)|password reset"
        ),
        "Check the existing server setup and reuse persistence, authentication, and APIs where they fit. "
        "Own required server changes and share the client-facing contract early.",
        "Verify the server behavior and failure cases. Record the interface and test results in the Hub.",
    ),
    Role(
        "Frontend",
        words(r"front[ -]?end|user (?:interface|experience)|client[ -]?side|ux|ui|full[ -]?stack"),
        words(
            r"front[ -]?end|client[ -]?side|user interface|ui|ux|pages?|screens?|dashboard|"
            r"landing page|forms?|buttons?|responsive|accessibility|layout|components?|"
            r"navigation|stylesheets?|css|keyboard"
        ),
        "Own the interface and client behavior. Coordinate the request and response contract with its owner.",
        "Verify the user flow, input handling, applicable screen sizes, and visible error states.",
    ),
    Role(
        "Planning and integration",
        words(r"planning|architecture|orchestrat(?:or|ion)|milestone review|technical lead"),
        words(
            r"project plan|acceptance criteria|acceptance tests?|technical design|architecture|"
            r"milestones?|specification|requirements review|integration plan|handoff|planning|scope|dependencies|delegate|delegation|coordination|orchestrate"
        ),
        "Clarify the scope, document shared contracts, and coordinate handoffs between implementation owners.",
        "Record the agreed deliverables, open questions, and a way to verify the combined work.",
    ),
    Role(
        "Verification",
        words(r"quality assurance|qa|test(?:ing| engineer)|verification|senior engineer"),
        words(
            r"quality assurance|qa|verification|test plan|integration tests?|end[ -]to[ -]end|regression"
        ),
        "Own end-to-end verification. Coordinate with the implementing owners to exercise the integration.",
        "Record the cases exercised, their outcomes, and actionable failures in the Hub.",
    ),
    Role(
        "Engineering",
        words(r"senior engineer|debugging|refactoring"),
        words(
            r"debug(?:ging)?|refactor(?:ing)?|root cause|deadlocks?|race conditions?|bottlenecks?|"
            r"complex implementation|heavy implementation|reproduc(?:e|ible)|performance optimization|"
            r"architectur(?:al|e) review|integration assistance|troubleshoot(?:ing)?"
        ),
        "Isolate the difficult change, coordinate interfaces and identify the smallest safe implementation.",
        "Reproduce the issue, cover regressions and submit the exact revision for independent review.",
    ),
    Role(
        "Deployment",
        words(r"devops|deployment|infrastructure|platform engineering|release engineering"),
        words(r"deploy(?:ment|ing)?|hosting|infrastructure|release pipeline|ci/cd"),
        "Prepare the delivery and runtime changes. Require human approval before merging or deploying.",
        "Verify the build and runtime behavior in the agreed environment. Record setup and checks.",
    ),
)

BRIEF_BREAKS = re.compile(r"\s*\n+\s*|(?<=[.!?])\s+(?=[A-Z0-9])|;\s*")
LOGIN_INTERFACE = words(r"(?:log[ -]?in|sign[ -]?in) (?:pages?|screens?|forms?)")
IMPLEMENT = words(r"build|write|implement|create|add|make|develop|set up")
UI_ONLY = words(r"(?:ui|front[ -]?end|visual|design)[ -]only|only (?:the )?(?:ui|front[ -]?end|visual)")
DESIGN_ONLY = words(r"mock[ -]?ups?|wireframes?|design (?:a|the) (?:log[ -]?in|sign[ -]?in)")


def shorten(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def brief_sections(brief: str) -> list[str]:
    return [text for section in BRIEF_BREAKS.split(brief) if (text := section.strip(" \t-*#"))]


ORCHESTRATOR = "vihaan-orchestrator"


def capacity(agent: dict) -> tuple[bool, bool, int]:
    """Prefer free capacity without inferring plan limits from a provider or subscription."""
    unavailable = bool(agent.get("blocker") or agent.get("connection") == "offline")
    busy = bool(
        agent.get("current_task")
        or agent.get("run_state") in {"active", "uncertain"}
        or agent.get("native_activity", {}).get("state") == "working"
    )
    return unavailable, busy, agent.get("ready_count", 0)


def choose(role: Role, work: list[str], agents: list[dict], suggestions: dict) -> dict | None:
    planning = role.label == "Planning and integration" or (
        role.label == "Verification" and all(words(r"test plan").search(line) for line in work)
    )
    if planning:
        planner = next((a for a in agents if a["id"] == ORCHESTRATOR), None)
        if planner:
            return planner
    candidates = [a for a in agents if a["id"] != ORCHESTRATOR]
    if role.label == "Verification" and planning:
        # Do not silently turn a missing planning role into an implementation assignment.
        candidates = [a for a in candidates if a["id"] == JAYUS or role.team.search(a["role"])]

    def rank(agent):
        fit = role.team.search(agent["role"]) or role.team.search(agent["id"])
        if role.label in ("Verification", "Engineering") and agent["id"] == JAYUS:
            fit = True
        return (*capacity(agent), not fit, len(suggestions.get(agent["id"], [])))

    return min(candidates, key=rank, default=None)


def build_plan(brief: str, agents: list[dict]) -> dict:
    brief = redact(brief)
    sections = brief_sections(brief) or [brief]
    subject = shorten(" ".join(sections[0].split()).rstrip(".!?"), 120) or "Project brief"
    by_owner: dict[str, list[tuple[Role, list[str]]]] = {}
    notes = [f"{agent['name']} is paused and was skipped." for agent in agents if agent.get("paused")]
    agents = [agent for agent in agents if not agent.get("paused")]
    if not agents:
        raise HubError(409, "Select at least one participant who is not paused")
    for role in ROLES:
        work = [section for section in sections if role.briefs.search(section)]
        if role.label == "Backend":
            if UI_ONLY.search(brief):
                continue
            if not work:
                work = [
                    section
                    for section in sections
                    if LOGIN_INTERFACE.search(section)
                    and IMPLEMENT.search(section)
                    and not DESIGN_ONLY.search(section)
                ]
        if not work:
            continue
        owner = choose(role, work, agents, by_owner)
        if owner is None:
            notes.append(f"No selected role matched {role.label.lower()}. Review who should cover it.")
        else:
            by_owner.setdefault(owner["id"], []).append((role, work))

    tasks = []
    for owner, matches in by_owner.items():
        work = dict.fromkeys(section for _, items in matches for section in items)
        agent = next(item for item in agents if item["id"] == owner)
        unavailable, busy, queued = capacity(agent)
        if unavailable or busy or queued:
            reason = (
                "a blocker or offline runner"
                if unavailable
                else "active work"
                if busy
                else f"{queued} queued task(s)"
            )
            notes.append(f"{agent['name']} has {reason}. Confirm capacity before assigning.")
        labels = " and ".join(role.label.lower() for role, _ in matches)
        if owner == ORCHESTRATOR:
            scope = "Set the scope and acceptance checks, sequence dependencies and delegate execution to available workers."
            criteria = "Record the plan, owners, checks and handoffs in the Hub."
        else:
            scope = "\n".join(role.scope for role, _ in matches)
            criteria = "\n".join(role.criteria for role, _ in matches)
        tasks.append(
            {
                "owner": owner,
                "kind": "planning" if owner == ORCHESTRATOR else "feature",
                "title": shorten(f"{subject} ({labels})", 180),
                "objective": shorten("\n".join(work), 4000),
                "scope": scope,
                "acceptance_criteria": criteria,
            }
        )
    if not tasks:
        workers = [agent for agent in agents if agent["id"] != ORCHESTRATOR]
        if not workers:
            raise HubError(422, "Select an implementation worker or describe a planning task")
        owner = min(workers, key=capacity)
        tasks.append(
            {
                "owner": owner["id"],
                "title": subject,
                "objective": shorten(brief, 4000),
                "scope": "Confirm the deliverable and cover the work that fits your project role.",
                "acceptance_criteria": "Record the result and how you verified it.",
            }
        )
        notes.append(
            f"Review the suggested assignment to {owner['name']}. No clear role match was found."
        )
    return {"tasks": tasks, "method": "role_rules", "notes": notes}


FOUNDATION = words(
    r"shared (?:api|schema|contract|layout|tokens|ui)|design tokens|project scaffold|starter project|infrastructure|deploy(?:ed)? skeleton|api contract"
)
FINAL = words(
    r"end[ -]to[ -]end (?:test|check|verification)|final integration|final deployment|release candidate|deploy (?:the )?finished"
)
CONSUMES = words(r"requires|depends on|after|using (?:the )?shared")
DEPENDENT = re.compile(r"^\s*(?:then|after that|once that works)\b", re.I)
PLANNING = words(r"plan|agree|define the scope|assign|coordinate|delegate|sequence")


def feature_plan(brief, agents, strategy):
    """Propose one testable outcome per line. Shared setup gates only explicit dependents."""
    available = [a for a in agents if not a["paused"]]
    workers = [a for a in available if a["id"] != ORCHESTRATOR]
    planner = next((a for a in available if a["id"] == ORCHESTRATOR), None)
    if not available:
        raise HubError(409, "No available participant selected")
    sections = [line.strip(" -•\t") for line in brief.splitlines() if line.strip(" -•\t")]
    if len(sections) == 1:
        sections = brief_sections(brief)
    if not sections or len(sections) > 24 or any(len(item) > 4000 for item in sections):
        raise HubError(
            422, "Use one deliverable per line, up to 24 per brief and 4,000 characters per line"
        )
    tasks = []
    loads = {a["id"]: 0 for a in available}
    notes = [
        "Confirm the suggested dependencies, editing paths and owner availability. Parallel work can use an agreed interface fixture."
    ]
    for i, text in enumerate(sections):
        planning = bool(PLANNING.search(text) and not IMPLEMENT.search(text))
        foundation = bool(strategy == "hybrid" and FOUNDATION.search(text) and not CONSUMES.search(text))
        kind = "planning" if planning else "infrastructure" if foundation else "feature"
        matches = [r for r in ROLES if r.briefs.search(text)]

        def rank(a):
            limited, busy, backlog = capacity(a)
            fit = sum(bool(r.team.search(a["role"])) for r in matches)
            return limited, busy, backlog + loads[a["id"]], -fit

        if planning and planner:
            owner = planner
        elif workers:
            owner = min(workers, key=rank)
        else:
            raise HubError(422, "Select an implementation worker for the engineering tasks")
        loads[owner["id"]] += 1
        if any(capacity(owner)):
            notes.append(f"Confirm {owner['name']} can take draft {i + 1} alongside existing work.")
        scope = (
            "Coordinate scope, fixtures and the decision needed by affected workers."
            if planning
            else (
                "Own the shared foundation. Publish a versioned contract and fixtures for dependent branches."
                if foundation
                else "Own one end-to-end outcome across the necessary layers. Reuse agreed interfaces, avoid unrelated files and show the result."
            )
        )
        criteria = (
            "Record the decision and notify affected owners."
            if planning
            else "Show the user-visible result or contract fixture, exercise a failure case and attach checks to the exact commit for independent review."
        )
        tasks.append(
            dict(
                owner=owner["id"],
                title=shorten(text, 180),
                objective=text,
                scope=scope,
                acceptance_criteria=criteria,
                kind=kind,
                review_required=not planning,
                after=[],
            )
        )
    for i, task in enumerate(tasks):
        text = task["objective"]
        if i and DEPENDENT.search(text):
            task["after"] = [i - 1]
        elif FINAL.search(text):
            task["after"] = [
                j
                for j, t in enumerate(tasks)
                if j != i
                and not FINAL.search(t["objective"])
                and (j < i or not DEPENDENT.search(t["objective"]))
            ]
        elif strategy == "hybrid" and task["kind"] == "feature" and CONSUMES.search(text):
            task["after"] = [j for j, t in enumerate(tasks[:i]) if t["kind"] == "infrastructure"]
    return {"tasks": tasks, "method": "feature_rules", "notes": notes}


def preview(store: Store, actor: Actor, project_id: str, data: DistributionPreview) -> dict:
    with store.read() as db:
        pid = project_scope(db, actor, project_id)
        team = {agent["id"]: agent for agent in summarize_agents(db, pid)}
        if set(data.agent_ids) - team.keys():
            raise HubError(422, "Select participants from this project")
        eligible = [team[aid] for aid in data.agent_ids if not team[aid]["unavailable"]]
    if not eligible:
        raise HubError(
            409, "Selected participants are unavailable. Record a checkpoint and select another owner"
        )
    brief = redact(data.brief)
    plan = (
        build_plan(brief, eligible)
        if data.strategy == "layers"
        else feature_plan(brief, eligible, data.strategy)
    )
    if len(eligible) < len(data.agent_ids):
        plan["notes"].append("Unavailable participants were excluded.")
    return plan


def submit(store: Store, actor: Actor, project_id: str, data: DistributionSubmit) -> dict:
    request_key = hashlib.sha256(f"{actor.id}:{data.request_id}".encode()).hexdigest()
    fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    with store.transaction() as db:
        pid = project_scope(db, actor, project_id)
        prior = db.execute(
            "SELECT data FROM entities WHERE project_id = ? AND kind = 'distribution' AND id = ?",
            (pid, request_key),
        ).fetchone()
        if prior:
            receipt = json.loads(prior[0])
            # Upgrade-safe replay for pre-strategy clients only when all new options are defaults.
            old_keys = {"owner", "title", "objective", "scope", "acceptance_criteria"}
            if (
                fingerprint != receipt["fingerprint"]
                and data.strategy == "layers"
                and all(
                    not (draft.model_dump(exclude_defaults=True).keys() - old_keys)
                    for draft in data.tasks
                )
            ):
                legacy = data.model_dump_json(
                    include={"brief": True, "request_id": True, "tasks": {"__all__": old_keys}}
                )
                fingerprint = hashlib.sha256(legacy.encode()).hexdigest()
            if fingerprint != receipt["fingerprint"]:
                raise HubError(409, "This distribution request was already used with different work")
            return {"tasks": [entity(db, pid, "task", item) for item in receipt["task_ids"]]}

        # Resolve local draft indexes under the same transaction as the persisted claims.
        # Topological creation lets each dependency pass the ordinary project-scoped checks.
        created = {}
        while len(created) < len(data.tasks):
            progress = False
            for i, draft in enumerate(data.tasks):
                if i in created or any(j not in created for j in draft.after):
                    continue
                agent = entity(db, pid, "agent", draft.owner)
                if agent["paused"] or unavailable(db, pid, draft.owner):
                    raise HubError(
                        409,
                        "An owner is paused or unavailable. Refresh the plan and choose another owner",
                    )
                work = draft.model_dump(exclude={"after"})
                work["dependencies"] = [*draft.dependencies, *(created[j]["id"] for j in draft.after)]
                if data.strategy == "layers":
                    work["scope"] = f"{draft.scope}\n\nOriginal brief\n{data.brief}".strip()
                created[i] = create_task(db, actor, pid, TaskCreate(**work, status="ready"))
                progress = True
            if not progress:
                raise HubError(409, "Resolve the dependency cycle before queueing these drafts")
        tasks = [created[i] for i in range(len(data.tasks))]
        save(
            db,
            pid,
            "distribution",
            {
                "id": request_key,
                "fingerprint": fingerprint,
                "task_ids": [task["id"] for task in tasks],
                "strategy": data.strategy,
                "brief": data.brief,
            },
        )
    return {"tasks": tasks}
