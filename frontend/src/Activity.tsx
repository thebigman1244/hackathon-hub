import { useCallback, useEffect, useRef, useState } from "react";
import { api, label, latestRun, type Agent, type Mutation, type Snapshot, url } from "./api";
import { DispatchStatus, duration, hasRunnerConnection, McpStatus, nativeName, useAgentClock, WorkStatus } from "./AgentStatus";
import { Empty, Modal, Notice, Stamp, StateTag, Status } from "./common";
import { formatCount } from "./saver-format";

const tokenFields = [
  ["total_tokens", "Total"],
  ["input_tokens", "Input"],
  ["output_tokens", "Output"],
  ["cached_input_tokens", "Cache reads"],
  ["cache_write_tokens", "Cache writes"],
  ["reasoning_tokens", "Reasoning"],
] as const;

const nativeActions: Record<string, string> = {
  session_started: "Session started",
  session_ended: "Session ended",
  turn_started: "Turn started",
  turn_completed: "Turn completed",
  turn_finished: "Turn finished",
  turn_failed: "Turn failed",
  tool_started: "Tool started",
  tool_completed: "Tool completed",
  tool_failed: "Tool failed",
  usage_reported: "Usage reported",
};

const toolNames: Record<string, string> = {
  command: "Command", file_read: "Read files", file_edit: "Edit files", search: "Search",
  mcp: "MCP", agent: "Agent", other: "Other tool",
};

type NativeEvent = { id: number | string; kind: string; at: string; duration_ms: number | null; tool: string | null };
type NativeActivity = {
  agent_id: string;
  source: "codex" | "claude" | null;
  last_reported_at: string | null;
  credential_enabled: boolean | null;
  credential_expires_at: string | null;
  usage: Record<typeof tokenFields[number][0], number | null>;
  events: NativeEvent[];
  mcp: {
    calls: number; errors: number; last_tool: string | null; last_at: string | null;
    last_duration_ms: number | null; last_outcome: "completed" | "failed" | null;
  };
};
type ActivitySnapshot = { project_id: string; agents: NativeActivity[] };
type ActivityControl = { agent: Agent; action: "enable" | "replace" | "stop" };
type Issued = { token: string; expires_at: string };

const activityPath = "/api/activity";
const credentialPath = `${activityPath}/credential`;
const launcherPath = `${activityPath}/launcher`;
const eventTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });
function useActivity(state: Snapshot) {
  const [snapshot, setSnapshot] = useState<ActivitySnapshot | null>(null);
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);
  const pending = useRef(false);
  const project = state.project.id;

  const load = useCallback(async () => {
    pending.current = true;
    if (active.current) return;
    const request = new AbortController();
    active.current = request;
    try {
      while (pending.current && !request.signal.aborted) {
        pending.current = false;
        try {
          const report = await api<ActivitySnapshot>(url(activityPath, project), "GET", undefined, request.signal);
          if (!request.signal.aborted) {
            setSnapshot(report);
            setError("");
          }
        } catch (issue) {
          if (!request.signal.aborted) setError(issue instanceof Error ? issue.message : "Unable to read activity.");
        }
      }
    } finally {
      if (active.current === request) active.current = null;
    }
  }, [project]);

  useEffect(() => {
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 30_000);
    return () => {
      window.clearInterval(timer);
      active.current?.abort();
      active.current = null;
    };
  }, [load]);
  useEffect(() => { void load(); }, [load, state.cursor]);

  return { snapshot, error, load };
}

export function ActivityDashboard({ state, mutate }: { state: Snapshot; mutate: Mutation }) {
  const { snapshot, error, load } = useActivity(state);
  const [control, setControl] = useState<ActivityControl | null>(null);
  const [status, setStatus] = useState("");
  const activeRunIds = new Set(state.runs.filter((run) => run.state === "active").map((run) => run.agent_id));
  const now = useAgentClock(activeRunIds.size > 0 || state.agents.some((agent) => agent.native_activity?.state === "working"));

  const reports = new Map(snapshot?.agents.map((report) => [report.agent_id, report]));
  const summary = [
    ["Tasks in progress", state.tasks.filter((task) => task.status === "in_progress").length],
    ["Blocked tasks", state.tasks.filter((task) => task.status === "blocked").length],
    ["Active Hub runs", state.agents.filter((agent) => activeRunIds.has(agent.id) && hasRunnerConnection(agent, now)).length],
    ["Visible handoffs awaiting acknowledgment", state.messages.filter((message) => message.type === "handoff" && !message.acknowledged_at).length],
  ] as const;

  return <div className="stack">
    <dl className="activity-summary" aria-label="Project totals">
      {summary.map(([name, count]) => <div key={name}><dt>{name}</dt><dd>{formatCount(count)}</dd></div>)}
    </dl>
    {status && <Notice message={status} tone="success"/>}
    {error && <div className="error-retry">
      <Notice tone="error" message={`Usage could not refresh. ${error}`}/>
      <button className="button" onClick={() => void load()}>Retry activity</button>
    </div>}
    <section className="panel" aria-labelledby="agent-activity-heading">
      <header className="panel-header">
        <h2 id="agent-activity-heading">Agent activity</h2>
        <a href="#saver">Shared Saver usage</a>
      </header>
      <p className="panel-note">Hub MCP calls count from the start of tracking. Native token totals come from sessions each participant opts to share.</p>
      {!snapshot && !error && <p className="activity-loading muted" role="status">Loading usage…</p>}
      {state.agents.length ? state.agents.map((agent) => <AgentRecord key={agent.id} agent={agent}
        report={reports.get(agent.id)} state={state} now={now}
        configure={(action) => { setStatus(""); setControl({ agent, action }); }}/>) : <Empty>No agents are registered for this project.</Empty>}
    </section>
    <RecentActivity agents={state.agents} reports={reports} loaded={Boolean(snapshot)}/>
    {control && <SharingDialog project={state.project.name} control={control} mutate={mutate}
      close={() => setControl(null)} refresh={() => void load()} notify={setStatus}/>}
  </div>;
}

function AgentRecord({ agent, report, state, now, configure }: {
  agent: Agent; report?: NativeActivity; state: Snapshot; now: number; configure: (action: ActivityControl["action"]) => void;
}) {
  const run = latestRun(state.runs, agent.id);
  const task = state.tasks.find((task) => task.id === agent.current_task);
  const nativeAge = report?.last_reported_at ? now - Date.parse(report.last_reported_at) : null;
  const recent = nativeAge !== null && nativeAge < 300_000;
  const hasUsage = report && tokenFields.some(([key]) => report.usage[key] != null);
  const canShare = report && typeof report.credential_enabled === "boolean" && ["Codex", "Claude Code"].includes(nativeName(agent.client));
  const latest = report?.events.reduce<NativeEvent | undefined>((last, event) =>
    event.kind !== "usage_reported" && (!last || Date.parse(last.at) < Date.parse(event.at)) ? event : last, undefined);

  return <article className="activity-agent" aria-label={agent.name}>
    <div className="activity-identity">
      <h3>{agent.name}</h3>
      <p>{nativeName(agent.client)}</p>
      <McpStatus agent={agent} now={now}/>
      <DispatchStatus agent={agent} now={now} projectPaused={state.project.paused}/>
    </div>
    <dl className="activity-work">
      <div><dt>Current task</dt><dd>{task ? <>{task.title} <StateTag state={task.status}/></> : "None in progress"}</dd></div>
      <div><dt>Reported work</dt><dd><WorkStatus agent={agent} run={run} now={now}/></dd></div>
      {run?.finished_at && <div><dt>Last Hub run</dt><dd><StateTag state={run.state}/>
        <span className="activity-time">{duration(Math.max(0, Date.parse(run.finished_at) - Date.parse(run.started_at)))}</span></dd></div>}
      <div><dt>Queued items</dt><dd>{formatCount(agent.queued)}</dd></div>
      {agent.inbox_checked_at && <div><dt>Last inbox check</dt><dd><Stamp value={agent.inbox_checked_at}/></dd></div>}
      {report && <div><dt>Hub MCP calls</dt><dd>{formatCount(report.mcp.calls)}
        {report.mcp.errors > 0 && <span className="warning-text"> ({formatCount(report.mcp.errors)} failed)</span>}</dd></div>}
    </dl>
    <div className="activity-native">
      <div className="activity-native-heading">
        <h4>Native token usage</h4>
        {report?.source && <span className="muted">{nativeName(report.source)}</span>}
      </div>
      <p className="activity-report">
        {report?.last_reported_at
          ? <><Status tone={recent ? "good" : "neutral"}>{recent ? "Recent report" : "Last report"}</Status> <Stamp value={report.last_reported_at}/></>
          : <span className="muted">{!report ? "Usage unavailable" : report.credential_enabled ? "Awaiting first report" : "No native reports"}</span>}
      </p>
      {latest && <p className="activity-report"><strong>Last native event</strong> {nativeActions[latest.kind] || label(latest.kind)}
        {latest.tool && <span className="activity-time muted">{toolNames[latest.tool] || label(latest.tool)}</span>}</p>}
      {hasUsage && <dl className="activity-usage">
        {tokenFields.map(([key, title]) => <div key={key}>
          <dt>{title}</dt><dd className={report.usage[key] == null ? "muted" : undefined}>{formatCount(report.usage[key])}</dd>
        </div>)}
      </dl>}
      {canShare && <div className="activity-sharing">
        {report.credential_enabled && <p className="muted">Credential expires <Stamp value={report.credential_expires_at}/></p>}
        <div className="button-row">
          <button className="button button-small" onClick={() => configure(report.credential_enabled ? "replace" : "enable")}>
            {report.credential_enabled ? "Replace credential" : "Share native usage"}
          </button>
          {report.credential_enabled && <button className="button button-small button-quiet" onClick={() => configure("stop")}>Stop sharing</button>}
        </div>
        {report.credential_enabled && <a className="activity-download" href={launcherPath} download>Download usage reporter</a>}
      </div>}
    </div>
  </article>;
}

function RecentActivity({ agents, reports, loaded }: { agents: Agent[]; reports: Map<string, NativeActivity>; loaded: boolean }) {
  const events = agents.flatMap((agent) => {
    const report = reports.get(agent.id);
    if (!report) return [];
    const native = report.events.map((event) => ({
      ...event, id: `native-${agent.id}-${event.id}`, agent: agent.name,
      client: nativeName(report.source ?? agent.client),
      description: nativeActions[event.kind] || label(event.kind),
      subject: event.tool && (toolNames[event.tool] || label(event.tool)),
    }));
    const { last_at, last_tool, last_duration_ms, last_outcome } = report.mcp;
    if (last_at && last_tool) native.push({
      id: `mcp-${agent.id}`, kind: `mcp_${last_outcome}`, at: last_at, tool: last_tool, duration_ms: last_duration_ms,
      agent: agent.name, client: "Hub MCP", description: last_outcome === "failed" ? "Call failed" : "Call completed", subject: label(last_tool),
    });
    return native;
  }).sort((left, right) => Date.parse(right.at) - Date.parse(left.at)).slice(0, 30);

  return <section className="panel" aria-labelledby="recent-agent-activity">
    <header className="panel-header"><h2 id="recent-agent-activity">Recent activity</h2><a href="#diagnostics">Hub log</a></header>
    {events.length ? <>
      <p className="panel-note">Recent native events and each agent’s latest Hub MCP call.</p>
      <ol className="record-list">
        {events.map((event) => <li key={event.id} className="activity-detail-row">
          <div><strong>{event.agent}</strong> <span className="muted">{event.client}</span></div>
          <div><span className={event.kind.endsWith("failed") ? "warning-text" : undefined}>{event.description}</span>
            {event.subject && <span className="activity-time muted">{event.subject}</span>}
            {event.duration_ms !== null && <span className="activity-time muted">{duration(event.duration_ms)}</span>}</div>
          <time dateTime={event.at} className="stamp">{eventTime.format(new Date(event.at))}</time>
        </li>)}
      </ol>
    </> : <Empty>{loaded ? "No tool calls or native events have been recorded yet." : "Activity is unavailable until usage loads."}</Empty>}
  </section>;
}

function SharingDialog({ project, control, mutate, close, refresh, notify }: {
  project: string; control: ActivityControl; mutate: Mutation; close: () => void; refresh: () => void; notify: (message: string) => void;
}) {
  const [issued, setIssued] = useState<Issued | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copyNotice, setCopyNotice] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const { agent, action } = control;
  const stop = action === "stop";
  const client = nativeName(agent.client);
  const command = `python3 /path/to/activity_client.py ${client === "Codex" ? "codex" : "claude"} --hub ${location.origin}`;
  const title = stop ? "Stop sharing native usage" : action === "replace" ? "Replace usage credential" : "Share native usage";

  useEffect(() => { if (issued) field.current?.focus(); }, [issued]);

  async function change() {
    setError("");
    setBusy(true);
    try {
      const body = { agent_id: agent.id };
      if (stop) {
        await mutate(credentialPath, "DELETE", body);
        notify("Usage credential revoked.");
        close();
      } else {
        setIssued(await mutate<Issued>(credentialPath, "POST", body));
      }
      refresh();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to update sharing.");
    } finally {
      setBusy(false);
    }
  }

  async function copy(target: "command" | "credential") {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(target === "command" ? command : issued.token);
      setCopyNotice(target === "command" ? "Command copied." : "Credential copied.");
    } catch {
      if (target === "credential") {
        field.current?.focus();
        field.current?.select();
      }
      setCopyNotice(target === "command" ? "Select and copy the command above." : "Copy the selected credential manually.");
    }
  }

  return <Modal title={issued ? "Usage credential issued" : title} onClose={() => { if (!busy) close(); }} closeDisabled={busy}>
    {issued ? <div className="dialog-body">
      <p><a href={launcherPath} download>Download usage reporter</a>. In a terminal, open your shared project checkout. Replace <code>/path/to/activity_client.py</code> with the downloaded file’s path and run the command below.</p>
      <code className="activity-command">{command}</code>
      <p>The reporter opens a {client} CLI session. Paste your usage credential when prompted. The credential appears here only once.</p>
      <p className="muted">Expires <Stamp value={issued.expires_at}/></p>
      <label>Usage credential<input ref={field} value={issued.token} readOnly autoComplete="off" autoCapitalize="none" spellCheck={false}/></label>
      {copyNotice && <Notice message={copyNotice}/>}
      <div className="dialog-actions">
        <button className="button" onClick={() => void copy("command")}>Copy command</button>
        <button className="button" onClick={() => void copy("credential")}>Copy credential</button>
        <button className="button button-primary" onClick={close}>Done</button>
      </div>
    </div> : <div className="dialog-body">
      {stop ? <p>Revoke this credential to stop new reports. Reports already shared stay visible in {project}.</p>
        : <p>Issue a credential for {agent.name} to report {client} events and token counts to {project}. Existing MCP settings stay connected.</p>}
      {action === "replace" && <p>The current usage credential stops working when you replace it.</p>}
      {error && <Notice message={error} tone="error"/>}
      <div className="dialog-actions">
        <button className="button" disabled={busy} onClick={close}>Cancel</button>
        <button className="button button-primary" disabled={busy} onClick={() => void change()}>
          {busy ? "Saving…" : stop ? "Revoke credential" : "Issue credential"}
        </button>
      </div>
    </div>}
  </Modal>;
}
