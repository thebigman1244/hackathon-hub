export const taskStates = ["backlog", "ready", "in_progress", "blocked", "review", "done", "cancelled"] as const;
export const priorities = ["low", "normal", "high", "urgent"] as const;
export const messageTypes = ["note", "question", "reply", "handoff", "instruction", "status", "blocker"] as const;

export type TaskStatus = typeof taskStates[number];
export type Priority = typeof priorities[number];
export type MessageType = typeof messageTypes[number];
export type RunState = "active" | "completed" | "failed" | "interrupted" | "uncertain" |
  "authentication_required" | "rate_limited" | "permission_required";
export type Actor = { id: string; name: string; role: "admin" | "member"; agent_id: string | null };

export type Project = {
  id: string;
  name: string;
  brief: string;
  flows: string;
  architecture: string;
  contracts: string;
  questions: string;
  integration_owner: string | null;
  paused: boolean;
  repo_url: string;
};

export type GitState = {
  branch: string | null;
  base_commit: string | null;
  latest_commit: string | null;
  observed_at: string | null;
  dirty: boolean;
  commit_url?: string;
};

export type NativeWork = {
  state: "working" | "session" | "idle" | "stale" | "unseen";
  at: string | null;
  since: string | null;
};

export type Agent = {
  id: string;
  name: string;
  client: string;
  role: string;
  model: string;
  mode: "manual" | "runner";
  unavailable?: boolean;
  paused: boolean;
  connection: "manual" | "connected" | "offline";
  last_seen: string | null;
  mcp_last_seen: string | null;
  inbox_checked_at: string | null;
  native_activity: NativeWork;
  current_task: string | null;
  queued: number;
  blocker: string | null;
  device_id: string | null;
  git: GitState | null;
  client_version?: string;
  checkpoint?: string;
  capabilities: "manual_checkpoint" | "codex" | "claude" | "simulator" | null;
};

export const workKinds = ["feature", "infrastructure", "fix", "polish", "demo", "planning"] as const;
export type WorkKind = typeof workKinds[number];
export type Task = {
  kind?: WorkKind;
  paths?: string[];
  interface_version?: string;
  review_required?: boolean;
  start_blockers?: string[];
  reassignments?: {
    at: string;
    by: string;
    previous_owner: string | null;
    new_owner: string | null;
    revision: number;
    reason: string;
    snapshot: string;
  }[];
  id: string;
  project_id: string;
  title: string;
  objective: string;
  owner: string | null;
  priority: Priority;
  scope: string;
  dependencies: string[];
  acceptance_criteria: string;
  status: TaskStatus;
  blocker: string;
  branch: string;
  base_commit: string;
  completion_summary: string;
  commits: string[];
  commit_owners?: Record<string, string>;
  verification: string;
  created_at: string;
  updated_at: string;
  revision: number;
};

export type Message = {
  id: string;
  project_id: string;
  sender: string;
  recipient: string;
  task_id: string | null;
  type: MessageType;
  body: string;
  created_at: string;
  delivered_at: string | null;
  acknowledged_at: string | null;
  acted_at: string | null;
  reply_to: string | null;
  delivery_ms?: number | null;
  acknowledgment_ms?: number | null;
};

export type Decision = { id: string; title: string; body: string; author: string; created_at: string };
export type Run = {
  id: string;
  agent_id: string;
  task_id: string | null;
  state: RunState;
  interrupt_support?: boolean;
  started_at: string;
  finished_at: string | null;
  error: string | null;
  output: string | null;
  interrupt: "pending" | "acknowledged" | "completed" | null;
  metrics: Record<string, number>;
  session_id: string | null;
  progress?: {
    phase: "starting" | "working" | "tool" | "responding" | "permission_required";
    tool: "command" | "files" | "mcp" | "search" | "agent" | "other" | null;
    completed_tools: number;
    reported_at: string;
  };
};
export type Activity = { id: number; kind: string; actor: string; at: string; detail: unknown };
export type Readiness = { database: string; server: string };
export type Snapshot = {
  mcp_url?: string;
  actor: Actor;
  demo: boolean;
  projects: Project[];
  project: Project;
  agents: Agent[];
  tasks: Task[];
  messages: Message[];
  decisions: Decision[];
  runs: Run[];
  events: Activity[];
  readiness: Readiness;
  cursor: number;
};

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function url(path: string, project?: string) {
  return project ? `${path}?project=${encodeURIComponent(project)}` : path;
}

export async function api<T>(path: string, method = "GET", body?: object, signal?: AbortSignal,
  recordTiming?: (milliseconds: number | null) => void, expectedActor?: string): Promise<T> {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    signal,
    headers: { ...(body ? { "Content-Type": "application/json" } : {}), ...(expectedActor ? { "X-Hub-Actor": expectedActor } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (recordTiming) {
    const match = /(?:^|,\s*)hub;dur=(\d+(?:\.\d+)?)/i.exec(response.headers.get("Server-Timing") ?? "");
    recordTiming(match ? Number(match[1]) : null);
  }
  if (response.status === 204) return undefined as T;
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = result?.detail;
    const validation = Array.isArray(detail)
      ? detail.map((issue) => `${issue.loc?.slice(1).join(".") || "Value"}: ${issue.msg || "Invalid"}`).join("; ")
      : null;
    throw new ApiError(response.status, typeof detail === "string" ? detail : validation || `Request failed (HTTP ${response.status}).`);
  }
  return result as T;
}

export function label(value: string) {
  return value ? value[0].toUpperCase() + value.slice(1).replace(/[_.]/g, " ") : "";
}

const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function time(value: string | null | undefined) {
  if (!value) return "Unavailable";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Unavailable" : dateTime.format(date);
}

export function person(agents: Agent[], id: string | null | undefined, actor?: Actor) {
  if (!id) return "Unassigned";
  return agents.find((agent) => agent.id === id)?.name ?? (actor?.id === id ? actor.name : id);
}

export function latestRun(runs: Run[], agentId: string) {
  return runs.filter((run) => run.agent_id === agentId)
    .sort((left, right) => right.started_at.localeCompare(left.started_at))[0];
}

export function githubLink(value: string | null | undefined) {
  if (!value?.startsWith("https://")) return undefined;
  try {
    const link = new URL(value);
    if (link.hostname === "github.com" && !link.username && !link.password && !link.port) return link.href;
  } catch {
    return undefined;
  }
}

export type Mutation = <T = unknown>(path: string, method: string, body?: object) => Promise<T>;
