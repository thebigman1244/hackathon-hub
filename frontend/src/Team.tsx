import { useState, type FormEvent } from "react";
import { latestRun, type Agent, type Mutation, type Snapshot, type Task } from "./api";
import { DispatchStatus, hasRunnerConnection, McpStatus, nativeName, useAgentClock, WorkStatus } from "./AgentStatus";
import { Empty, Modal, Notice, Status } from "./common";
import { MemberDetails } from "./MemberDetails";
import type { Draft } from "./Messages";

export type Control = { action: "pause" | "resume" | "interrupt" | "clear_run"; agent?: Agent };

export function Team({ state, compose, configure, control, openTask }: {
  state: Snapshot; openTask: (task: Task) => void; compose: (draft: Draft) => void; configure: (agent: Agent) => void; control: (control: Control) => void;
}) {
  const now = useAgentClock(state.runs.some(run => run.state === "active"));
  const [expanded, expand] = useState("");
  if (!state.agents.length) return <Empty>No agents are registered for this project.</Empty>;
  const planners = state.agents.filter(agent => agent.id === "vihaan-orchestrator").length;
  const workers = state.agents.length - planners;
  return <section className="panel team-ledger" aria-label="Team status">
    <div className="panel-header"><div><h2>Team status</h2><small className="muted">{state.agents.length} members · {workers} implementation workers · {planners} orchestrator{planners === 1 ? "" : "s"}</small></div><a href="#diagnostics">Connection details</a></div>
    <div className="team-list">{state.agents.map((agent) => {
    const run = latestRun(state.runs, agent.id);
    const currentTask = state.tasks.find((task) => task.id === agent.current_task);
    const canManage = state.actor.role === "admin" || state.actor.agent_id === agent.id;
    const canInterrupt = run?.state === "active" && agent.mode === "runner"
      && run.interrupt_support && !run.interrupt;
    return <article className="team-line" key={agent.id} aria-label={agent.name}>
      <header className="member-id">
        <h3>{agent.name}</h3>
        {agent.id === "jayus-reviewer" && agent.role !== "Senior Engineer & Code Reviewer" &&
          <p>Senior Engineer &amp; Code Reviewer</p>}
        <p>{agent.role}</p>
        <code>{agent.id}</code>
      </header>
      <div className="member-signals">
        <strong>{nativeName(agent.client)}{agent.model ? ` / ${agent.model}` : ""}</strong>
        <McpStatus agent={agent} now={now}/>
      </div>
      <div className="member-signals">
          <strong>{currentTask?.title || "No task reported"}</strong>
          <WorkStatus agent={agent} run={run} now={now}/>
          <DispatchStatus agent={agent} now={now} projectPaused={state.project.paused}/>
        {agent.queued > 0 && <span className="muted">{agent.queued} queued</span>}
      {agent.blocker && <p className="warning-text card-alert preserve">{agent.blocker}</p>}
      {run?.error && run.error !== agent.blocker && <p className="warning-text card-alert preserve">{run.error}</p>}
      {run?.state === "permission_required" && <p className="warning-text card-alert">Review the permission request on this laptop.</p>}
      {run?.interrupt && <p className="card-alert"><Status tone={run.interrupt === "completed" ? "good" : "warn"}>Interrupt {run.interrupt}</Status></p>}
      </div>
      <footer className="team-actions">
        <button className="button button-small" onClick={() => compose({ recipient: agent.id, type: "instruction" })}>Send instruction</button>
        <button className="button button-small" aria-label={agent.name + " work and readiness"} aria-expanded={expanded === agent.id}
          onClick={() => expand(expanded === agent.id ? "" : agent.id)}>{expanded === agent.id ? "Hide profile" : "View profile"}</button>
        {canManage && <>
          <button className="button button-small" aria-label={`${agent.paused ? "Resume" : "Pause"} ${agent.name} dispatch`} onClick={() => control({ action: agent.paused ? "resume" : "pause", agent })}>{agent.paused ? "Resume" : "Pause"}</button>
          <button className="button button-small button-quiet" aria-label={`Configure ${agent.name}`} onClick={() => configure(agent)}>Configure</button>
          {canInterrupt && <button className="button button-small" onClick={() => control({ action: "interrupt", agent })}>Request interrupt</button>}
          {(run?.state === "uncertain" || (run?.state === "active" && !hasRunnerConnection(agent, now))) && <button className="button button-small" onClick={() => control({ action: "clear_run", agent })}>Reconcile run</button>}
        </>}
      </footer>
      {expanded === agent.id && <MemberDetails agent={agent} state={state} openTask={openTask}/>}
    </article>;
  })}</div>
    {state.agents.some((agent) => !agent.mcp_last_seen) && <p className="team-note">To verify an MCP connection, ask that participant’s client to call <code>whoami</code>.</p>}
  </section>;
}

export function AgentEditor({ agent, mutate, close }: { agent: Agent; mutate: Mutation; close: () => void }) {
  const [mode, setMode] = useState(agent.mode);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await mutate(`/api/agents/${encodeURIComponent(agent.id)}`, "PATCH", {
        role: data.get("role"),
        model: data.get("model"),
        mode,
        confirm_handoff: data.get("confirm_handoff") === "on",
      });
      close();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to update agent.");
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={`Configure ${agent.name}`} onClose={close}>
    <form onSubmit={submit} className="dialog-body">
      <p className="id-line"><code>{agent.id}</code><span>{nativeName(agent.client)}</span></p>
      {error && <Notice tone="error" message={error}/>}
      <fieldset disabled={busy} className="form-fields">
        <label>Role<textarea name="role" rows={2} defaultValue={agent.role} required/></label>
        <label>Model <small className="muted">(leave blank for the native default)</small><input name="model" defaultValue={agent.model}/></label>
        <label>Operating mode<select value={mode} onChange={(event) => setMode(event.target.value as Agent["mode"])}>
          <option value="manual">Manual</option><option value="runner">Runner</option>
        </select></label>
        {agent.client === "claude" && <p className="muted">Start Claude Code on this teammate’s laptop. Runner mode alone cannot start a Claude session.</p>}
        {mode !== agent.mode && <label className="check handoff">
          <input name="confirm_handoff" type="checkbox" required/>
          <span>{mode === "runner"
            ? "I closed the manual session in this checkout and will start the runner on the participant’s laptop."
            : "I stopped the runner and confirmed that its native session is no longer editing this checkout."}</span>
        </label>}
      </fieldset>
      <div className="dialog-actions">
        <button type="button" className="button" onClick={close}>Cancel</button>
        <button type="submit" className="button button-primary" disabled={busy}>{busy ? "Saving…" : "Save configuration"}</button>
      </div>
    </form>
  </Modal>;
}

const controls = {
  pause: { title: "Pause dispatch", detail: "Queued work will wait. Any current turn can keep running." },
  resume: { title: "Resume dispatch", detail: "Eligible queued work can start when the runner is available." },
  interrupt: { title: "Request interrupt", detail: "The request stays pending until the runner acknowledges it. Check the run status for confirmation." },
  clear_run: { title: "Reconcile run", detail: "Review the local checkout and verify that the native session stopped before releasing this run." },
};

export function ControlDialog({ value, mutate, close }: { value: Control; mutate: Mutation; close: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { title, detail } = controls[value.action];
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await mutate("/api/controls", "POST", { action: value.action, agent_id: value.agent?.id });
      close();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to apply dispatch control.");
    } finally {
      setBusy(false);
    }
  }
  return <Modal title={title} onClose={close}>
    <form className="dialog-body" onSubmit={submit}>
      <p className="muted">{value.agent ? value.agent.name : "Entire project"}</p>
      <p>{detail}</p>
      {error && <Notice tone="error" message={error}/>}
      {value.action === "clear_run" && <label className="check"><input type="checkbox" required/><span>I checked the local Git state and know the former session has stopped.</span></label>}
      <div className="dialog-actions">
        <button type="button" className="button" onClick={close}>Cancel</button>
        <button className="button button-primary" type="submit" disabled={busy}>{busy ? "Applying…" : title}</button>
      </div>
    </form>
  </Modal>;
}
