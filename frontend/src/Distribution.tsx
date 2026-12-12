import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, person, type Agent, type Mutation, type Snapshot, type Task } from "./api";
import { WorkDetails, ExistingDependencies, StartBlockers, cleanPaths, overlap, setChecked, workDefaults, type WorkSpec } from "./WorkDetails";
import { DispatchStatus, useAgentClock } from "./AgentStatus";
import { Empty, Notice, Stamp, StateTag, Status } from "./common";

const strategies = {
  hybrid: ["Hybrid", "Assign shared foundations first, then split independent features."],
  features: ["Feature slices", "Give each end-to-end feature one owner across UI, data and checks. Add dependencies in the preview."],
  layers: ["Layer ownership", "Split work by system boundary. Share an interface and fixtures to work in parallel."],
};
type Strategy = keyof typeof strategies;
type DraftTask = WorkSpec & {
  after: number[];
  owner: string;
  title: string;
  objective: string;
  scope: string;
  acceptance_criteria: string;
};

type Preview = {
  tasks: DraftTask[];
  method: string;
  notes: string[];
};

type Queued = { tasks: Task[] };

const limits = { brief: 8000, title: 180, objective: 4000, scope: 3000, acceptance_criteria: 4000 };
const claudeLoop = "/loop 1m Call hackathon_hub.claim_next_task once. If there is no task, finish this check. If the task is blocked, read and acknowledge its follow-up messages and verify the blocker is resolved before continuing. Work on the assigned task only and record progress and verification in the Hub.";

// A draft cannot wait on itself, including through another chain.
function reaches(tasks: DraftTask[], from: number, target: number) {
  const seen = new Set<number>();
  const pending = [from];
  while (pending.length) {
    const step = pending.pop()!;
    if (step === target) return true;
    if (seen.has(step)) continue;
    seen.add(step);
    pending.push(...tasks[step].after);
  }
  return false;
}

function DraftLinks({ tasks, index, edit }: {
  tasks: DraftTask[]; index: number; edit: (patch: Partial<DraftTask>) => void;
}) {
  const task = tasks[index];
  return <fieldset className="dependency-picker">
    <legend>Complete these drafts first</legend>
    {tasks.map((other, position) => {
      if (index === position) return null;
      const checked = task.after.includes(position);
      const cycle = !checked && reaches(tasks, position, index);
      const shared = overlap(task.paths, other.paths) ||
        (task.branch.trim() && task.branch.trim().toLowerCase() === other.branch.trim().toLowerCase());
      return <label className="check" key={position}>
        <input type="checkbox" disabled={cycle} checked={checked}
          onChange={event => edit({ after: setChecked(task.after, position, event.target.checked) })}/>
        <span>{position + 1}. {other.title.trim() || "Untitled task"}
          {cycle && <small className="muted"> · Depends on this task</small>}
          {shared && <small className="warning-text"> · Shared path or branch. Edit separately.</small>}
        </span>
      </label>;
    })}
  </fieldset>;
}

function DraftOrder({ drafts, team }: { drafts: DraftTask[]; team: Agent[] }) {
  return <div className="draft-order">
    <h3>Planned dependencies</h3>
    <ol>{drafts.map((task, index) => <li key={index}>
      <button type="button" className="text-button" onClick={() => {
        document.getElementById("draft-title-" + index)?.focus();
      }}>{index + 1}. {task.title || "Untitled task"}</button>
      <span>{person(team, task.owner)}</span>
      <span className="muted">{[
        task.after.length ? "After " + task.after.map(n => "#" + (n + 1)).join(", ") : "",
        task.dependencies.length ? task.dependencies.length + " existing" : "",
      ].filter(Boolean).join(" · ") || "No prerequisites"}</span>
    </li>)}</ol>
  </div>;
}

function selectable(agent: Agent) {
  return !agent.paused && !agent.unavailable;
}

function startingTeam(agents: Agent[]) {
  return agents.filter(agent => agent.id !== "vihaan-orchestrator" && selectable(agent)).map(agent => agent.id);
}

function StartAvailability({ agent, now, paused }: { agent: Agent; now: number; paused: boolean }) {
  if (paused || agent.paused) return <Status tone="warn">Dispatch paused</Status>;
  if (agent.unavailable) return <Status tone="warn">Unavailable for new work</Status>;
  if (agent.current_task) return <Status>Assigned task in progress</Status>;
  return <DispatchStatus agent={agent} now={now} projectPaused={paused}/>;
}

export function Distribution({ state, mutate, online }: { state: Snapshot; mutate: Mutation; online: boolean }) {
  const [brief, setBrief] = useState("");
  const [strategy, setStrategy] = useState<Strategy>("hybrid");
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
  const eligible = team.filter(selectable);
  const spare = eligible.find(agent => !preview?.tasks.some(task => task.owner === agent.id)) ?? eligible[0];
  const hasDraft = preview !== null;
  const hasQueued = queued !== null;
  const busy = pending !== null;
  const validDraft = Boolean(preview?.tasks.length && preview.tasks.every(task =>
    task.title.trim() && task.objective.trim() && eligible.some(agent => agent.id === task.owner)));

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
    if (busy || !online || !brief.trim() || !eligible.length) return;
    setPending("preview");
    setError("");
    try {
      const result = await mutate<Preview>("/api/distribution/preview", "POST", {
        brief: brief.trim(), strategy, agent_ids: eligible.map((agent) => agent.id),
      });
      setPreview({...result, tasks: result.tasks.map(task => ({
        ...workDefaults(),
        ...task,
        review_required: task.kind !== "planning" || task.review_required === true,
        after: task.after ?? [],
      }))});
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to preview assignments.");
    } finally {
      setPending(null);
    }
  }

  function editTask(index: number, changes: Partial<DraftTask>) {
    setPreview((current) => current && {
      ...current,
      tasks: current.tasks.map((task, position) => position === index ? { ...task, ...changes } : task),
    });
  }

  function removeTask(index: number) {
    const dependent = preview?.tasks.flatMap((task, i) => task.after.includes(index) ? [i + 1] : []);
    if (dependent?.length && !window.confirm(
      "Remove draft " + (index + 1) + " and clear its prerequisite from draft " + dependent.join(", ") + "? Review the updated order before queueing."
    )) return;
    setPreview((current) => current && {
      ...current,
      tasks: current.tasks.filter((_, position) => position !== index).map(task => ({
        ...task,
        after: task.after.filter(id => id !== index).map(id => id > index ? id - 1 : id),
      })),
    });
  }

  function addTask(owner: string) {
    setPreview((current) => current && {
      ...current,
      tasks: [...current.tasks, { ...workDefaults(), after: [], owner, title: "", objective: "", scope: "", acceptance_criteria: "" }],
    });
  }

  async function queueTasks(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!preview || (!validDraft && !queueUnconfirmed) || busy || !online) return;
    const payload = {
      brief: brief.trim(), strategy,
      tasks: preview.tasks.map(task => ({...task, paths: cleanPaths(task.paths)})),
    };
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
              <StartBlockers task={task} state={state}/>
              {task.status === "ready" && !task.start_blockers?.length && agent && <StartAvailability agent={agent} now={now} paused={state.project.paused}/>}
            </div>
          </li>;
        })}
      </ul>
      <div className="distribution-footer"><button type="button" className="button" onClick={startOver}>Distribute another brief</button></div>
    </section> : preview ? <section className="panel" aria-labelledby="distribution-review">
      <header className="panel-header"><h2 id="distribution-review" ref={heading} tabIndex={-1}>Review assignments</h2>
        <button type="button" className="button button-quiet" disabled={busy || queueUnconfirmed} onClick={editBrief}>Edit brief or team</button>
      </header>
      <p className="panel-note">{strategies[strategy][0]} · A worker can queue several tasks and edit one at a time. Select prerequisites only where parallel work would be unsafe.</p>
      {preview.notes.length > 0 && <ul className="distribution-notes">
        {preview.notes.map((note, index) => <li key={index}>{note}</li>)}
      </ul>}
      {preview.tasks.length > 1 && <DraftOrder drafts={preview.tasks} team={team}/>}
      <form onSubmit={queueTasks} aria-busy={busy}>
        <fieldset disabled={busy || queueUnconfirmed}>
          {preview.tasks.map((task, index) => {
            const name = person(team, task.owner);
            return <div role="group" aria-label={`Task for ${name}`} className="distribution-assignment" key={index}>
              <div className="distribution-assignment-header">
                <h3>{index + 1}. Task for {name}</h3>
                {preview.tasks.length > 1 && <button type="button" className="button button-small button-quiet"
                  aria-label={`Remove task for ${name}`} onClick={() => removeTask(index)}>Remove task</button>}
              </div>
              <div className="distribution-assignee-fields">
                <label>Task title<input id={"draft-title-" + index} required value={task.title} maxLength={limits.title}
                  onChange={(event) => editTask(index, { title: event.target.value })}/></label>
                <label>Assignee<select value={task.owner}
                  onChange={(event) => editTask(index, { owner: event.target.value })}>
                  {team.map(agent => <option key={agent.id} disabled={!selectable(agent)} value={agent.id}>
                    {agent.name}{agent.paused ? " (paused)" : agent.unavailable ? " (unavailable)" : ""}
                  </option>)}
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
              {!eligible.some(agent => agent.id === task.owner) && <p className="warning-text">Assignee unavailable. Choose another worker.</p>}
              <WorkDetails state={state} work={task} edit={patch => editTask(index, patch)}/>
              {preview.tasks.length > 1 && <DraftLinks tasks={preview.tasks} index={index} edit={patch => editTask(index, patch)}/>}
              <ExistingDependencies state={state} work={task} edit={patch => editTask(index, patch)}/>
            </div>;
          })}
          {!preview.tasks.length && <Empty>Edit the brief or team to draft another assignment.</Empty>}
        </fieldset>
        <div className="distribution-footer">
          <button className="button button-primary" type="submit"
            disabled={busy || !online || (!validDraft && !queueUnconfirmed)}>
            {pending === "queue" ? "Queuing tasks…" : queueUnconfirmed ? "Retry queueing tasks" : "Queue tasks"}
          </button>
          {spare && preview.tasks.length < 24 && <button type="button" className="button" disabled={busy || queueUnconfirmed}
            onClick={() => addTask(spare.id)}>Add assignment</button>}
        </div>
      </form>
    </section> : <form className="panel" onSubmit={previewBrief} aria-busy={busy}>
      <fieldset disabled={busy}>
        <div className="distribution-compose">
          <div>
            <div className="work-strategy">
              <label>Allocation strategy
                <select value={strategy} onChange={event => setStrategy(event.target.value as Strategy)}>
                  {Object.entries(strategies).map(([key, [name]]) => <option key={key} value={key}>{name}</option>)}
                </select>
              </label>
              <p className="muted distribution-help">{strategies[strategy][1]}</p>
            </div>
            <label htmlFor="distribution-brief">Project brief</label>
            <p id="distribution-brief-help" className="muted distribution-help">Describe the deliverables and how to verify them. For hybrid and feature plans, use one outcome per line, up to 24.</p>
            <textarea id="distribution-brief" ref={editor} value={brief} rows={10} maxLength={limits.brief} required
              aria-describedby="distribution-brief-help" onChange={(event) => setBrief(event.target.value)}/>
          </div>
          <fieldset className="distribution-team">
            <legend>Eligible team members</legend>
            {state.agents.map((agent) => <div className="distribution-person" key={agent.id}>
              <label className="check">
                <input type="checkbox" aria-label={agent.name} disabled={!selectable(agent)} checked={selectable(agent) && selected.includes(agent.id)} onChange={() => toggle(agent.id)}/>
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
          <button className="button button-primary" type="submit" disabled={!online || !brief.trim() || !eligible.length}>
            {pending === "preview" ? "Preparing assignments…" : "Preview assignments"}
          </button>
          <span className="muted distribution-help">Confirm capacity with each person. Select Vihaan for planning and coordination.</span>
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

