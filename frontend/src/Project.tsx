import { useState, type FormEvent } from "react";
import { githubLink, label, latestRun, person, type Activity, type Mutation, type Project, type Snapshot } from "./api";
import { DispatchStatus, hasRunnerConnection, McpStatus, useAgentClock, WorkStatus } from "./AgentStatus";
import { Empty, Modal, Notice, Stamp, StateTag, Status } from "./common";

export function ActivityLog({ events, state, compact = false }: { events: Activity[]; state: Snapshot; compact?: boolean }) {
  const latest = [...events].sort((left, right) => right.id - left.id);
  const significant = latest.filter(item => !["agent.mcp_activity", "runner.heartbeat", "activity.report", "run.progress", "agent.inbox_checked"].includes(item.kind));
  const items = compact ? (significant.length ? significant : latest).slice(0, 5) : latest;
  if (!latest.length) return <Empty>No project activity has been recorded.</Empty>;
  return <ol className="record-list activity-list">
    {items.map((event) => <li key={event.id} className="activity-row">
      <div><strong>{label(event.kind)}</strong><div className="muted">{person(state.agents, event.actor, state.actor)}</div></div>
      <Stamp value={event.at}/>
      {!compact && event.detail && Boolean(Object.keys(event.detail).length) ? <pre>{typeof event.detail === "string" ? event.detail : JSON.stringify(event.detail, null, 2)}</pre> : null}
    </li>)}
  </ol>;
}

export function Repository({ state }: { state: Snapshot }) {
  const repo = githubLink(state.project.repo_url);
  const evidence = state.tasks.filter((task) => task.branch || task.base_commit || task.commits.length || task.verification || task.completion_summary || task.blocker);
  return <div className="stack">
    <section className="panel">
      <div className="panel-header"><h2>Checkout observations</h2>{repo && <a href={repo} target="_blank" rel="noreferrer">Open repository</a>}</div>
      <p className="panel-note">Branch, commit, and working tree state come from each laptop’s runner.</p>
      {state.agents.length ? <ul className="record-list">
        {state.agents.map((agent) => <li className="repo-row" key={agent.id}>
          <div>
            <strong>{agent.name}</strong><p className="muted"><Stamp value={agent.git?.observed_at}/></p>
            {agent.git && <Status tone={agent.git.dirty ? "warn" : "neutral"}>{agent.git.dirty ? "Uncommitted changes" : "Clean worktree"}</Status>}
          </div>
          {agent.git ? <dl className="repo-facts">
            <div><dt>Branch</dt><dd><code>{agent.git.branch || "Unavailable"}</code></dd></div>
            <div><dt>Base</dt><dd><Commit value={agent.git.base_commit}/></dd></div>
            <div><dt>Latest</dt><dd><Commit value={agent.git.latest_commit} remoteLink={agent.git.commit_url}/></dd></div>
          </dl> : <p className="muted">No runner observation.</p>}
        </li>)}
      </ul> : <Empty>No participants have reported a checkout.</Empty>}
    </section>
    <section className="panel">
      <div className="panel-header"><h2>Task handoffs</h2></div>
      <p className="panel-note">Participants report these summaries and tests. The coordinator records the evidence as submitted.</p>
      {evidence.length ? <ul className="record-list">
        {evidence.map((task) => <li className="evidence-row" key={task.id}>
          <div className="message-meta"><strong>{task.title}</strong><StateTag state={task.status}/></div>
          <div className="tag-row"><span>{person(state.agents, task.owner)}</span><Stamp value={task.updated_at}/></div>
          <dl className="evidence-facts">
            {task.branch && <div><dt>Branch</dt><dd><code>{task.branch}</code></dd></div>}
            {task.base_commit && <div><dt>Base commit</dt><dd><Commit value={task.base_commit}/></dd></div>}
            {Boolean(task.commits.length) && <div><dt>References</dt><dd><ul className="commit-list">{task.commits.map((commit, index) => <li key={index}><Commit value={commit}/></li>)}</ul></dd></div>}
            {task.completion_summary && <div><dt>Summary</dt><dd className="preserve">{task.completion_summary}</dd></div>}
            {task.verification && <div><dt>Reported verification</dt><dd className="preserve">{task.verification}</dd></div>}
            {task.blocker && <div><dt>Blocker</dt><dd className="preserve warning-text">{task.blocker}</dd></div>}
          </dl>
        </li>)}
      </ul> : <Empty>No task has branch, commit, test, or blocker information.</Empty>}
    </section>
  </div>;
}

function Commit({ value, remoteLink }: { value: string | null; remoteLink?: string }) {
  if (!value) return <span className="muted">Unavailable</span>;
  const observed = githubLink(remoteLink);
  const href = observed?.endsWith(`/commit/${value}`) ? observed : githubLink(value);
  return href ? <a href={href} target="_blank" rel="noreferrer"><code>{value}</code></a> : <code>{value}</code>;
}

const contextFields = [
  ["brief", "Project brief"], ["flows", "Essential user flows"], ["architecture", "Agreed architecture"],
  ["contracts", "Interface contracts"], ["questions", "Unresolved questions"],
] as const;

export function ProjectInfo({ state, edit, record }: { state: Snapshot; edit: () => void; record: () => void }) {
  return <div className="stack">
    <section className="panel">
      <div className="panel-header"><h2>Shared context</h2><button className="button" onClick={edit}>Edit context</button></div>
      <p className="panel-note">Integration owner <strong>{person(state.agents, state.project.integration_owner)}</strong></p>
      <div className="context-grid">
        {contextFields.map(([field, title]) => <div className={`context-item context-${field}`} key={field}>
          <h3>{title}</h3>
          <p className={state.project[field] ? "preserve" : "muted"}>{state.project[field] || "No entry yet."}</p>
        </div>)}
      </div>
    </section>
    <section className="panel">
      <div className="panel-header"><h2>Decisions and corrections</h2><button className="button button-primary" onClick={record}>Record decision</button></div>
      {state.decisions.length ? <ol className="record-list">
        {[...state.decisions].sort((left, right) => right.created_at.localeCompare(left.created_at)).map((decision) => <li key={decision.id} className="evidence-row">
          <div className="message-meta"><h3>{decision.title}</h3><Stamp value={decision.created_at}/></div>
          <p className="muted">Recorded by {person(state.agents, decision.author, state.actor)}</p>
          <p className="preserve">{decision.body}</p>
        </li>)}
      </ol> : <Empty>No decisions or corrections have been recorded.</Empty>}
    </section>
  </div>;
}

export function ProjectEditor({ variant, state, close, mutate, onProject }: {
  variant: "edit" | "create" | "decision"; state: Snapshot; close: () => void; mutate: Mutation; onProject: (id: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const title = variant === "edit" ? "Edit project context" : variant === "create" ? "New project" : "Record decision or correction";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      if (variant === "create") {
        const project = await mutate<Project>("/api/projects", "POST", Object.fromEntries(fields));
        onProject(project.id);
      } else if (variant === "edit") {
        await mutate("/api/project", "PATCH", {
          ...Object.fromEntries(fields),
          integration_owner: fields.has("integration_owner") ? fields.get("integration_owner") || null : undefined,
        });
      } else {
        await mutate("/api/decisions", "POST", Object.fromEntries(fields));
      }
      close();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to save project information.");
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={title} onClose={close}>
    <form className="dialog-body" onSubmit={submit}>
      {error && <Notice tone="error" message={error}/>}
      <fieldset className="form-fields" disabled={busy}>
        {variant === "create" && <>
          <label>Project name<input name="name" required maxLength={180}/></label>
          <label>Project brief<textarea name="brief" rows={4} maxLength={12000}/></label>
        </>}
        {variant === "edit" && <>
          {contextFields.map(([field, title]) => <label key={field}>{title}<textarea name={field} rows={3} maxLength={12000} defaultValue={state.project[field]}/></label>)}
          {state.actor.role === "admin" && <div className="form-grid">
            <label>GitHub repository URL<input name="repo_url" type="url" maxLength={400} defaultValue={state.project.repo_url}/></label>
            <label>Integration owner<select name="integration_owner" defaultValue={state.project.integration_owner ?? ""}>
              <option value="">Unassigned</option>{state.agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
            </select></label>
          </div>}
        </>}
        {variant === "decision" && <>
          <label>Title<input name="title" required maxLength={180}/></label>
          <label>Decision or correction<textarea name="body" rows={5} required maxLength={12000}/></label>
        </>}
      </fieldset>
      <div className="dialog-actions">
        <button className="button" type="button" onClick={close}>Cancel</button>
        <button className="button button-primary" type="submit" disabled={busy}>{busy ? "Saving…" : variant === "create" ? "Create project" : variant === "edit" ? "Save context" : "Record decision"}</button>
      </div>
    </form>
  </Modal>;
}

const metricNames: Record<string, string> = {
  dispatch_delay_ms: "Dispatch delay",
  native_startup_ms: "Native startup",
  first_response_ms: "First native response",
  duration_ms: "Run duration",
  dispatch_round_trip_ms: "Dispatch round trip",
  delivery_round_trip_ms: "Delivery acknowledgment round trip",
};

function milliseconds(value: number | null | undefined) {
  return value === undefined || value === null ? "Unavailable" : `${Math.round(value * 10) / 10} ms`;
}

export function Diagnostics({ state, stream, roundTrip, serverTiming, refresh }: {
  state: Snapshot; stream: string; roundTrip: number | null; serverTiming: number | null; refresh: () => void;
}) {
  const now = useAgentClock();
  const connectedRunners = new Set(state.agents.filter((agent) => hasRunnerConnection(agent, now)).map((agent) => agent.id));
  return <div className="stack">
    <section className="panel">
      <div className="panel-header"><h2>Coordinator health</h2><button className="button" onClick={refresh}>Refresh state</button></div>
      <dl className="health-readings">
        <div><dt>Server</dt><dd><StateTag state={state.readiness.server}/></dd></div>
        <div><dt>Database</dt><dd><StateTag state={state.readiness.database}/></dd></div>
        <div><dt>Event connection</dt><dd><StateTag state={stream}/></dd></div>
        <div><dt>Last snapshot round trip</dt><dd>{milliseconds(roundTrip)}</dd></div>
        <div><dt>Server processing</dt><dd>{milliseconds(serverTiming)}</dd></div>
      </dl>
    </section>
    <section className="panel">
      <div className="panel-header"><h2>Agent connections</h2></div>
      {state.agents.length ? <ul className="record-list">
        {state.agents.map((agent) => <li className="evidence-row" key={agent.id}>
          <div className="message-meta"><strong>{agent.name}</strong><McpStatus agent={agent} now={now}/></div>
          <dl className="evidence-facts">
            <div><dt>Task start</dt><dd><DispatchStatus agent={agent} now={now} projectPaused={state.project.paused}/></dd></div>
            <div><dt>Reported work</dt><dd><WorkStatus agent={agent} run={latestRun(state.runs, agent.id)} now={now}/></dd></div>
            {agent.mode === "runner" && <div><dt>Runner heartbeat</dt><dd><Stamp value={agent.last_seen}/></dd></div>}
            {agent.inbox_checked_at && <div><dt>Last inbox check</dt><dd><Stamp value={agent.inbox_checked_at}/></dd></div>}
            <div><dt>Device</dt><dd><code>{agent.device_id || "Unavailable"}</code></dd></div>
            <div><dt>Adapter</dt><dd>{agent.capabilities ? label(agent.capabilities) : "Unavailable"}</dd></div>
            <div><dt>Client version</dt><dd>{agent.client_version || "Unavailable"}</dd></div>
            {agent.checkpoint && <div><dt>Checkpoint</dt><dd className="preserve">{agent.checkpoint}</dd></div>}
          </dl>
          {agent.capabilities === "manual_checkpoint" && <p className="muted">Start subsequent turns in the local native client. Remote interrupt and permission relaying are unavailable.</p>}
        </li>)}
      </ul> : <Empty>No agents are registered for this project.</Empty>}
    </section>
    <section className="panel">
      <div className="panel-header"><h2>Runs and timings</h2></div>
      <p className="panel-note">The runner records local elapsed times. The coordinator measures queue dispatch using its own clock.</p>
      {state.runs.length ? <ul className="record-list">
        {[...state.runs].sort((left, right) => right.started_at.localeCompare(left.started_at)).map((run) => <li className="run-row" key={run.id}>
          <details>
            <summary><strong>{person(state.agents, run.agent_id)}</strong>
              {run.state === "active" && !connectedRunners.has(run.agent_id)
                ? <Status tone="warn">Runner turn awaiting reconnection</Status>
                : <StateTag state={run.state}/>}
              <Stamp value={run.started_at}/>
            </summary>
            <dl className="evidence-facts">
              <div><dt>Run</dt><dd><code>{run.id}</code></dd></div>
              <div><dt>Native session</dt><dd><code>{run.session_id || "Unavailable"}</code></dd></div>
              <div><dt>Finished</dt><dd><Stamp value={run.finished_at}/></dd></div>
              {run.interrupt && <div><dt>Interrupt</dt><dd><StateTag state={run.interrupt}/></dd></div>}
              <div><dt>Task</dt><dd>{state.tasks.find((task) => task.id === run.task_id)?.title || "None attached"}</dd></div>
              {Object.keys({...metricNames, ...run.metrics}).map((key) =>
                <div key={key}><dt>{metricNames[key] ?? label(key)}</dt><dd>{milliseconds(run.metrics?.[key])}</dd></div>
              )}
            </dl>
            {run.error && <p className="warning-text preserve">{run.error}</p>}
            {run.output && <pre className="run-output">{run.output}</pre>}
          </details>
        </li>)}
      </ul> : <Empty>No runner has reported a run. Native timings are unavailable.</Empty>}
    </section>
    <section className="panel">
      <div className="panel-header"><h2>Activity</h2></div>
      <ActivityLog events={state.events} state={state}/>
    </section>
  </div>;
}
