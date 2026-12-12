import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=12_000)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")]
Revision = Annotated[int, Field(ge=1)]
Priority = Literal["low", "normal", "high", "urgent"]
TaskStatus = Literal["backlog", "ready", "in_progress", "blocked", "review", "done", "cancelled"]
MessageType = Literal["note", "question", "reply", "handoff", "instruction", "status", "blocker"]
Capability = Literal["manual_checkpoint", "codex", "claude", "simulator"]
RunStatus = Literal[
    "active",
    "completed",
    "failed",
    "interrupted",
    "uncertain",
    "authentication_required",
    "rate_limited",
    "permission_required",
]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


def safe_git_url(value: str, *, ssh: bool = False) -> bool:
    if not value or any(char.isspace() or ord(char) < 32 or char == "\\" for char in value):
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    supports_scheme = url.scheme == "https" or ssh and url.scheme == "ssh"
    permits_user = url.username is None or ssh and url.scheme == "ssh" and url.username == "git"
    return bool(
        supports_scheme
        and url.hostname
        and permits_user
        and url.password is None
        and not url.query
        and not url.fragment
        and port != 0
    )


class Login(Payload):
    token: Annotated[str, StringConstraints(min_length=16, max_length=256)]


class CredentialCreate(Payload):
    kind: Literal["agent", "runner", "extension"]
    subject: Identifier
    expires_days: Annotated[int, Field(ge=1, le=365)] = 30


class ProjectCreate(Payload):
    name: Short
    brief: Text = ""


class ProjectUpdate(Payload):
    brief: Text = ""
    flows: Text = ""
    architecture: Text = ""
    contracts: Text = ""
    questions: Text = ""
    integration_owner: Identifier | None = None
    repo_url: Annotated[str, StringConstraints(max_length=400)] = ""

    @field_validator("repo_url")
    @classmethod
    def check_repo_url(cls, value: str) -> str:
        if value and not safe_git_url(value):
            raise ValueError("Enter an HTTPS repository URL without credentials or query parameters")
        return value.rstrip("/").removesuffix(".git")


class WorkPlan(Payload):
    paths: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    ] = Field(default_factory=list, max_length=30)
    interface_version: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    kind: Literal["feature", "infrastructure", "fix", "polish", "demo", "planning"] = "feature"
    review_required: bool = False
    dependencies: list[Identifier] = Field(default_factory=list, max_length=50)

    @field_validator("paths")
    @classmethod
    def relative_paths(cls, paths):
        result = []
        for value in paths:
            path = value.removesuffix("/")
            if (
                not path.isprintable()
                or any(c in path for c in "\\:*?")
                or any(part in ("", ".", "..", ".git") for part in path.casefold().split("/"))
            ):
                raise ValueError("Use literal repo-relative files or folders without wildcards")
            if path not in result:
                result.append(path)
        return result

    @field_validator("dependencies")
    @classmethod
    def unique_dependencies(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("List each dependency once")
        return ids


class TaskFields(WorkPlan):
    objective: Text = ""
    owner: Identifier | None = None
    priority: Priority = "normal"
    scope: Text = ""
    acceptance_criteria: Text = ""
    status: TaskStatus = "backlog"
    blocker: Text = ""
    branch: Text = ""
    base_commit: Text = ""
    completion_summary: Text = ""
    commits: list[Short] = Field(default_factory=list, max_length=30)
    verification: Text = ""


class TaskCreate(TaskFields):
    title: Short


class TaskUpdate(TaskFields):
    reassign_reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    reassign_snapshot: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    title: Short = "Untitled"
    revision: Revision | None = None


class TaskClaim(Payload):
    revision: Revision | None = None


class MessageCreate(Payload):
    request_id: Identifier | None = None
    recipient: Identifier
    type: MessageType = "note"
    task_id: Identifier | None = None
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]
    reply_to: Identifier | None = None


class DecisionCreate(Payload):
    title: Short
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]


class Control(Payload):
    action: Literal["pause", "resume", "interrupt", "clear_run"]
    agent_id: Identifier | None = None


class AgentUpdate(Payload):
    role: Short = "Worker"
    model: Text = ""
    mode: Literal["manual", "runner"] = "manual"
    confirm_handoff: bool = False


class GitState(Payload):
    branch: Text = ""
    base_commit: Text = ""
    latest_commit: Text = ""
    observed_at: Text = ""
    dirty: bool = False
    repo_url: Text = ""
    remote: Text = ""
    commit_url: Text = ""
    changed_since_checkpoint: bool = False
    source: Text = ""

    @field_validator("repo_url", "commit_url")
    @classmethod
    def sanitize_link(cls, value: str) -> str:
        return value if safe_git_url(value) else ""

    @field_validator("remote")
    @classmethod
    def sanitize_remote(cls, value: str) -> str:
        if re.fullmatch(r"git@[A-Za-z0-9.-]+:[A-Za-z0-9._/-]+", value):
            return value
        return value if safe_git_url(value, ssh=True) else ""


class Device(Payload):
    device: Identifier


class Heartbeat(Device):
    capability: Capability
    client_version: Text = ""
    session_id: Identifier | None = None
    checkpoint: Text = ""
    git: GitState | None = None
    expected_project_id: Identifier | None = None
    expected_agent_id: Identifier | None = None


class RunProgress(Payload):
    phase: Literal["starting", "working", "tool", "responding", "permission_required"]
    tool: Literal["command", "files", "mcp", "search", "agent", "other"] | None = None
    completed_tools: Annotated[int, Field(ge=0, le=100_000)] = 0


class RunUpdate(Device):
    state: RunStatus
    detail: Text = ""
    metrics: dict[Identifier, Annotated[float, Field(ge=0, le=86_400_000)]] = Field(
        default_factory=dict, max_length=16
    )
    session_id: Identifier | None = None
    git: GitState | None = None
    output: Text = ""
    interrupt: Literal["acknowledged", "completed"] | None = None
    delivered_ids: list[Identifier] = Field(default_factory=list, max_length=12)
    progress: RunProgress | None = None

    @model_validator(mode="after")
    def validate_interrupt(self):
        if self.interrupt == "completed" and self.state != "interrupted":
            raise ValueError("A completed interrupt requires an interrupted run")
        return self


class Acknowledgment(Payload):
    acted: bool = False
