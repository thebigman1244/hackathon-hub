import hashlib
import json
import re
from dataclasses import dataclass
from typing import Annotated

from pydantic import Field, StringConstraints, field_validator

from .coordination import create_task, project_scope, summarize_agents
from .membership import JAYUS
from .models import Identifier, Payload, Short, TaskCreate
from .store import Actor, HubError, Store, entity, redact, save

Brief = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
Objective = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Scope = Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)]
Criteria = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class DistributionPreview(Payload):
    brief: Brief
    agent_ids: list[Identifier] = Field(min_length=1, max_length=12)

    @field_validator("agent_ids")
    @classmethod
    def unique_agents(cls, agent_ids: list[str]) -> list[str]:
        if len(agent_ids) != len(set(agent_ids)):
            raise ValueError("Select each participant once")
        return agent_ids


class DistributionTask(Payload):
    owner: Identifier
    title: Short
    objective: Objective
    scope: Scope = ""
    acceptance_criteria: Criteria = ""


class DistributionSubmit(Payload):
    brief: Brief
    tasks: list[DistributionTask] = Field(min_length=1, max_length=12)
    request_id: Identifier

    @field_validator("tasks")
    @classmethod
    def unique_owners(cls, tasks: list[DistributionTask]) -> list[DistributionTask]:
        if len(tasks) != len({task.owner for task in tasks}):
            raise ValueError("Assign each participant one task per distribution")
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


def preview(store: Store, actor: Actor, project_id: str, data: DistributionPreview) -> dict:
    with store.read() as db:
        pid = project_scope(db, actor, project_id)
        team = {agent["id"]: agent for agent in summarize_agents(db, pid)}
        if set(data.agent_ids) - team.keys():
            raise HubError(422, "Select participants from this project")
    return build_plan(data.brief, [team[agent_id] for agent_id in data.agent_ids])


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
            if fingerprint != receipt["fingerprint"]:
                raise HubError(409, "This distribution request was already used with different work")
            return {"tasks": [entity(db, pid, "task", item) for item in receipt["task_ids"]]}

        tasks = []
        for draft in data.tasks:
            work = draft.model_dump()
            work["scope"] = f"{draft.scope}\n\nOriginal brief\n{data.brief}".strip()
            task = create_task(db, actor, pid, TaskCreate(**work, status="ready"))
            tasks.append(task)
        save(
            db,
            pid,
            "distribution",
            {"id": request_key, "fingerprint": fingerprint, "task_ids": [task["id"] for task in tasks]},
        )
    return {"tasks": tasks}
