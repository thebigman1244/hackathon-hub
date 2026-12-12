import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, person, type Agent, type Mutation, type Snapshot, type Task } from "./api";
import { DispatchStatus, useAgentClock } from "./AgentStatus";
import { Empty, Notice, Stamp, StateTag, Status } from "./common";

type DraftTask = {
  owner: string;
  title: string;
  objective: string;
  scope: string;
  acceptance_criteria: string;
};

type Preview = {
  tasks: DraftTask[];
  method: "role_rules";
  notes: string[];
};

type Queued = { tasks: Task[] };

const limits = { brief: 8000, title: 180, objective: 4000, scope: 3000, acceptance_criteria: 4000 };
const claudeLoop = "/loop 1m Call hackathon_hub.claim_next_task once. If there is no task, finish this check. If the task is blocked, read and acknowledge its follow-up messages and verify the blocker is resolved before continuing. Work on the assigned task only and record progress and verification in the Hub.";

function startingTeam(agents: Agent[]) {
  return agents.filter(agent => agent.id !== "vihaan-orchestrator" && !agent.paused).map(agent => agent.id);
}

function StartAvailability({ agent, now, paused }: { agent: Agent; now: number; paused: boolean }) {
  if (paused || agent.paused) return <Status tone="warn">Dispatch paused</Status>;
  if (agent.current_task) return <Status>Assigned task in progress</Status>;
  return <DispatchStatus agent={agent} now={now} projectPaused={paused}/>;
}

export function Distribution({ state, mutate, online }: { state: Snapshot; mutate: Mutation; online: boolean }) {
  const [brief, setBrief] = useState("");
  const [selected, setSelected] = useState(() => startingTeam(state.agents));
  const [preview, setPreview] = useState<Preview | null>(null);
  const [queued, setQueued] = useState<Task[] | null>(null);
  const [pending, setPending] = useState<"preview" | "queue" | null>(null);
  const [queueUnconfirmed, setQueueUnconfirmed] = useState(false);
  const [error, setError] = useState("");
  const now = useAgentClock();
  const attempt = useRef<{ input: string; id: string } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const editFocus = useRef(false);
  const team = state.agents.filter((agent) => selected.includes(agent.id));
  const spare = team.find((agent) => !preview?.tasks.some((task) => task.owner === agent.id));
  const hasDraft = preview !== null;
  const hasQueued = queued !== null;
  const busy = pending !== null;
  const validDraft = Boolean(preview?.tasks.length && preview.tasks.every((task) => task.title.trim() && task.objective.trim()));

  useEffect(() => {
    if (hasDraft || hasQueued) heading.current?.focus();
    else if (editFocus.current) editor.current?.focus();
    editFocus.current = false;
  }, [hasDraft, hasQueued]);

  function toggle(agentId: string) {
    setSelected((ids) => ids.includes(agentId) ? ids.filter((id) => id !== agentId) : [...ids, agentId]);
  }

  function editBrief() {
    attempt.current = null;
    editFocus.current = true;
    setError("");
    setPreview(null);
  }

  async function previewBrief(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !online || !brief.trim() || !team.length) return;
    setPending("preview");
    setError("");
    try {
      const result = await mutate<Preview>("/api/distribution/preview", "POST", {
        brief: brief.trim(), agent_ids: team.map((agent) => agent.id),
      });
      setPreview(result);
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to preview assignments.");
    } finally {
      setPending(null);
    }
  }

  function editTask(index: number, changes: Partial<DraftTask>) {
    setPreview((current) => current && {
      ...current,
      tasks: current.tasks.map((task, position) => {
        if (position === index) return { ...task, ...changes };
        // Each member can receive one assignment per brief. Swap without discarding edits.
        return changes.owner === task.owner ? { ...task, owner: current.tasks[index].owner } : task;
      }),
    });
  }

  function removeTask(index: number) {
    setPreview((current) => current && {
      ...current, tasks: current.tasks.filter((_, position) => position !== index),
    });
  }

  function addTask(owner: string) {
    setPreview((current) => current && {
      ...current,
      tasks: [...current.tasks, { owner, title: "", objective: "", scope: "", acceptance_criteria: "" }],
    });
  }

  async function queueTasks(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!preview || !validDraft || busy || !online) return;
    const payload = { brief: brief.trim(), tasks: preview.tasks };
    const input = JSON.stringify(payload);
    if (attempt.current?.input !== input) attempt.current = { input, id: crypto.randomUUID() };
    setPending("queue");
    setError("");
    try {
      const result = await mutate<Queued>("/api/distribution", "POST", { ...payload, request_id: attempt.current.id });
      setQueued(result.tasks);
      setPreview(null);
      setQueueUnconfirmed(false);
    } catch (issue) {
      const unconfirmed = !(issue instanceof ApiError) || issue.status >= 500 || issue.status === 408;
      setQueueUnconfirmed(unconfirmed);
      setError(unconfirmed ? "Could not confirm whether the tasks were queued. Retry to check the same submission." : issue.message);
    } finally {
      setPending(null);
    }
  }

  function startOver() {
    setBrief("");
    setQueued(null);
    setError("");
    attempt.current = null;
    editFocus.current = true;
  }

  if (!state.agents.length) return <Empty>Add team members before distributing work.</Empty>;

  return <div className="stack distribution">
    {error && <Notice tone="error" message={error}/>}
    {queued ? <section className="panel" aria-labelledby="distribution-queued">
      <header className="panel-header"><h2 id="distribution-queued" ref={heading} tabIndex={-1}>Tasks queued</h2><a href="#tasks">View tasks</a></header>
      <ul className="distribution-results">
        {queued.map((initial) => {
          const task = state.tasks.find(({ id }) => initial.id === id) ?? initial;
          const agent = state.agents.find(({ id }) => task.owner === id);
          return <li key={task.id}>
            <div><strong>{task.title}</strong><div className="muted">{person(state.agents, task.owner)}</div></div>
            <div className="tag-row"><StateTag state={task.status}/>
              {task.status === "ready" && agent && <StartAvailability agent={agent} now={now} paused={state.project.paused}/>}
            </div>
          </li>;
        })}
      </ul>
      <div className="distribution-footer"><button type="button" className="button" onClick={startOver}>Distribute another brief</button></div>
    </section> : preview ? <section className="panel" aria-labelledby="distribution-review">
      <header className="panel-header"><h2 id="distribution-review" ref={heading} tabIndex={-1}>Review assignments</h2>
        <button type="button" className="button button-quiet" disabled={busy || queueUnconfirmed} onClick={editBrief}>Edit brief or team</button>
      </header>
      <p className="panel-note">Review the draft before queueing. Selecting someone already assigned swaps the two owners. Each task includes the original brief.</p>
      {preview.notes.length > 0 && <ul className="distribution-notes">
        {preview.notes.map((note, index) => <li key={index}>{note}</li>)}
      </ul>}
      <form onSubmit={queueTasks} aria-busy={busy}>
        <fieldset disabled={busy || queueUnconfirmed}>
          {preview.tasks.map((task, index) => {
            const name = person(team, task.owner);
            return <div role="group" aria-label={`Task for ${name}`} className="distribution-assignment" key={index}>
              <div className="distribution-assignment-header">
                <h3>Task for {name}</h3>
                {preview.tasks.length > 1 && <button type="button" className="button button-small button-quiet"
                  aria-label={`Remove task for ${name}`} onClick={() => removeTask(index)}>Remove task</button>}
              </div>
              <div className="distribution-assignee-fields">
                <label>Task title<input required value={task.title} maxLength={limits.title}
                  onChange={(event) => editTask(index, { title: event.target.value })}/></label>
                <label>Assignee<select value={task.owner}
                  onChange={(event) => editTask(index, { owner: event.target.value })}>
                  {team.map(agent => {
                    const swap = agent.id !== task.owner && preview.tasks.some(other => other.owner === agent.id);
                    return <option key={agent.id} value={agent.id}>{agent.name}{swap ? " (swap)" : ""}</option>;
                  })}
                </select></label>
              </div>
              <label>Objective<textarea required rows={2} value={task.objective} maxLength={limits.objective}
                onChange={(event) => editTask(index, { objective: event.target.value })}/></label>
              <div className="distribution-task-fields">
                <label>Scope<textarea rows={3} value={task.scope} maxLength={limits.scope}
                  onChange={(event) => editTask(index, { scope: event.target.value })}/></label>
                <label>Acceptance criteria<textarea rows={3} value={task.acceptance_criteria} maxLength={limits.acceptance_criteria}
                  onChange={(event) => editTask(index, { acceptance_criteria: event.target.value })}/></label>
              </div>
            </div>;
          })}
          {!preview.tasks.length && <Empty>Edit the brief or team to draft another assignment.</Empty>}
        </fieldset>
        <div className="distribution-footer">
          <button className="button button-primary" type="submit"
            disabled={busy || !online || !validDraft}>
            {pending === "queue" ? "Queuing tasks…" : queueUnconfirmed ? "Retry queueing tasks" : "Queue tasks"}
          </button>
          {spare && <button type="button" className="button" disabled={busy || queueUnconfirmed}
            onClick={() => addTask(spare.id)}>Add assignment</button>}
        </div>
      </form>
    </section> : <form className="panel" onSubmit={previewBrief} aria-busy={busy}>
      <fieldset disabled={busy}>
        <div className="distribution-compose">
          <div>
            <label htmlFor="distribution-brief">Project brief</label>
            <p id="distribution-brief-help" className="muted distribution-help">Paste the full request, including the deliverables and how to verify them.</p>
            <textarea id="distribution-brief" ref={editor} value={brief} rows={10} maxLength={limits.brief} required
              aria-describedby="distribution-brief-help" onChange={(event) => setBrief(event.target.value)}/>
          </div>
          <fieldset className="distribution-team">
            <legend>Eligible team members</legend>
            {state.agents.map((agent) => <div className="distribution-person" key={agent.id}>
              <label className="check">
                <input type="checkbox" aria-label={agent.name} checked={selected.includes(agent.id)} onChange={() => toggle(agent.id)}/>
                <span><strong>{agent.name}</strong><span className="muted">{agent.role}</span></span>
              </label>
              <StartAvailability agent={agent} now={now} paused={state.project.paused}/>
              <div className="distribution-last-check muted">{state.tasks.filter(t => t.owner === agent.id && t.status === "ready").length} ready tasks</div>
              {agent.inbox_checked_at && <div className="distribution-last-check muted">
                Last inbox check <Stamp value={agent.inbox_checked_at}/>
              </div>}
            </div>)}
          </fieldset>
        </div>
        <div className="distribution-footer">
          <button className="button button-primary" type="submit" disabled={!online || !brief.trim() || !team.length}>
            {pending === "preview" ? "Preparing assignments…" : "Preview assignments"}
          </button>
          <span className="muted distribution-help">Suggestions consider role fit, active work and queued tasks. Select Vihaan for planning and coordination.</span>
        </div>
      </fieldset>
    </form>}
    <AutomaticStart hasCodex={state.agents.some((agent) => agent.client === "codex")}
      hasClaude={state.agents.some((agent) => agent.client === "claude")}/>
  </div>;
}

function AutomaticStart({ hasCodex, hasClaude }: { hasCodex: boolean; hasClaude: boolean }) {
  const [copy, setCopy] = useState("");
  async function copyCommand() {
    try {
      await navigator.clipboard.writeText(claudeLoop);
      setCopy("Command copied.");
    } catch {
      setCopy("Select and copy the command above.");
    }
  }

  return <details className="panel distribution-start">
    <summary>Automatic start setup</summary>
    {hasCodex && <p>A connected Codex runner picks up Ready tasks when dispatch is enabled and the runner is free.</p>}
    {hasClaude && <div className="stack">
      <p>If the open Claude Code session supports /loop, this command requests a check every minute. Checks and task work may consume subscription usage. Confirm the project, permissions and available allowance before starting. Ask Claude to cancel the Hub loop to stop.</p>
      <pre aria-label="Claude watcher command">{claudeLoop}</pre>
      <div className="button-row">
        <button type="button" className="button button-small" onClick={() => void copyCommand()}>Copy Claude command</button>
        {copy && <span role="status">{copy}</span>}
      </div>
    </div>}
  </details>;
}

