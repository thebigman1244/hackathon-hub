import { useEffect, useState } from "react";
import type { Agent, Run } from "./api";
import { Stamp, StateTag, Status } from "./common";

const runnerFreshness = 35_000;
const nativeFreshness = 180_000;
const mcpFreshness = 180_000;
const progressFreshness = 30_000;
const claudeNames = ["claude", "claude-code", "claude_code"];
const phaseLabels = {
  starting: "Starting Codex",
  working: "Codex working",
  tool: "Using a tool",
  responding: "Writing a response",
  permission_required: "Permission required",
} as const;
const toolLabels = {
  command: "Running a command",
  files: "Editing files",
  mcp: "Calling an MCP tool",
  search: "Searching",
  agent: "Coordinating agents",
  other: "Using a tool",
} as const;

export function nativeName(value: string) {
  if (value === "venice") return "Venice AI";
  if (value === "codex") return "Codex";
  if (claudeNames.includes(value)) return "Claude Code";
  return value;
}

function recent(at: string | null, now: number, windowMs: number) {
  return Boolean(at && now - Date.parse(at) < windowMs);
}

export function useAgentClock(showElapsed = false) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    function tick() {
      if (!document.hidden) setNow(Date.now());
    }
    const timer = window.setInterval(tick, showElapsed ? 1000 : 5000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [showElapsed]);
  return now;
}

export function hasRunnerConnection(agent: Agent, now: number) {
  return agent.connection === "connected" && recent(agent.last_seen, now, runnerFreshness);
}

export function nativeWorkState(agent: Agent, now: number) {
  const activity = agent.native_activity;
  if (!activity) return "unseen";
  if (["working", "session"].includes(activity.state) && !recent(activity.at, now, nativeFreshness)) {
    return "stale";
  }
  return activity.state;
}

export function McpStatus({ agent, now }: { agent: Agent; now: number }) {
  if (!agent.mcp_last_seen) return <Status>Awaiting MCP contact</Status>;
  const fresh = recent(agent.mcp_last_seen, now, mcpFreshness);
  return <span className="agent-signal">
    <Status tone={fresh ? "good" : "neutral"}>{fresh ? "MCP seen recently" : "MCP last seen"}</Status>
    <Stamp value={agent.mcp_last_seen}/>
  </span>;
}

export function DispatchStatus({ agent, now, projectPaused }: {
  agent: Agent; now: number; projectPaused: boolean;
}) {
  if (agent.paused || projectPaused) return <Status tone="warn">Dispatch paused</Status>;
  if (claudeNames.includes(agent.client)) return <Status>Claude starts locally</Status>;
  if (agent.mode === "manual") return <Status>Start in {nativeName(agent.client)}</Status>;
  if (!hasRunnerConnection(agent, now)) return <Status tone="warn">Auto-start waiting for runner</Status>;
  if (!["codex", "simulator"].includes(agent.capabilities ?? "")) return <Status tone="warn">Runner needs attention</Status>;
  return <Status tone="good">Auto-start enabled</Status>;
}

export function duration(milliseconds: number) {
  if (milliseconds < 1000) return `${Math.round(milliseconds)} ms`;
  if (milliseconds < 60_000) return `${(milliseconds / 1000).toFixed(1)} s`;
  const seconds = Math.floor(milliseconds / 1000);
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

export function WorkStatus({ agent, run, now }: { agent: Agent; run?: Run; now: number }) {
  const nativeState = nativeWorkState(agent, now);
  if (run?.state === "active" && hasRunnerConnection(agent, now)) {
    const progress = run.progress;
    const elapsed = Math.max(0, now - Date.parse(run.started_at));
    const age = Math.max(0, now - Date.parse(progress?.reported_at ?? run.started_at));
    const quiet = Number.isFinite(age) && age >= progressFreshness;
    const phase = progress?.phase;
    const tool = progress?.tool;
    const action = phase === "tool" && tool ? toolLabels[tool] : phase && phaseLabels[phase];
    const completed = progress?.completed_tools ?? 0;
    return <span className="agent-signal">
      <span>
        <Status tone={quiet || phase === "permission_required" ? "warn" : "good"}>
          {quiet && phase !== "permission_required" ? "Waiting for an update" : action || "Runner turn active"}
        </Status>
        {Number.isFinite(elapsed) && <span className="activity-time">{duration(elapsed)}</span>}
      </span>
      {quiet && action && <span className="muted">Last update {duration(age)} ago · {action}</span>}
      {completed > 0 && <span className="muted">{completed} tool {completed === 1 ? "step" : "steps"} finished</span>}
    </span>;
  }
  if (nativeState === "working") {
    const since = agent.native_activity.since;
    const elapsed = since ? now - Date.parse(since) : NaN;
    return <>
      <Status tone="good">Native turn running</Status>
      {Number.isFinite(elapsed) && elapsed >= 0 && <span className="activity-time">{duration(elapsed)}</span>}
    </>;
  }
  if (run?.state === "active") return <Status tone="warn">Runner turn awaiting reconnection</Status>;
  if (run && ["uncertain", "authentication_required", "rate_limited", "permission_required"].includes(run.state)) {
    return <StateTag state={run.state}/>;
  }
  if (nativeState === "session") return <Status>Native session reported</Status>;
  if (nativeState === "idle") return <Status>Native session idle</Status>;
  if (nativeState === "stale") return <Status>Native activity stale</Status>;
  if (agent.current_task) return <Status>Task claimed</Status>;
  if (run) return <StateTag state={run.state}/>;
  return <Status>No reported work</Status>;
}
