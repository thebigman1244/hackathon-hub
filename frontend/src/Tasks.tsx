import { FileLink } from "./Files";
import "./work-board.css";
import { useState, type FormEvent } from "react";
import { githubLink, label, person, priorities, taskStates, type Mutation, type Snapshot, type Task, type TaskStatus } from "./api";
import { WorkDetails, ExistingDependencies, StartBlockers, cleanPaths, workDefaults, type WorkSpec } from "./WorkDetails";
import { Empty, Modal, Notice, Stamp, StateTag } from "./common";

const nextStates: Record<TaskStatus, TaskStatus[]> = {
  backlog: ["ready", "cancelled"],
  ready: ["backlog", "in_progress", "blocked", "cancelled"],
  in_progress: ["blocked", "review", "ready"],
  blocked: ["ready", "in_progress", "cancelled"],
  review: ["done", "in_progress", "blocked"],
  done: [],
  cancelled: [],
};

export function TaskRows({ tasks, state, open }: {
  tasks: Task[]; state: Snapshot; open: (task: Task) => void;
}) {
  if (!tasks.length) return <Empty>No tasks match this view.</Empty>;
  return <ul className="record-list task-list" aria-label="Tasks">
    {tasks.map((task) => <li key={task.id} className="task-row">
      <div>
        <button className="text-button task-title" onClick={() => open(task)}>{task.title}</button>
        {(task.blocker && task.status === "blocked") ? <p className="warning-text">{task.blocker}</p> : task.objective && <p className="muted">{task.objective}</p>}
        <StartBlockers task={task} state={state}/>
        {task.review_required && task.status === "review" && <small className="muted">Independent review required</small>}
      </div>
      <span className="task-owner">{person(state.agents, task.owner)}</span>
      <span><StateTag state={task.priority}/></span>
      <span><StateTag state={task.status}/></span>
    </li>)}
  </ul>;
}

export function WorkQueue({ state, open, create }: {
  state: Snapshot; open: (task: Task) => void; create: () => void;
}) {
  const [board, setBoard] = useState(false);
  const [status, setStatus] = useState("");
  const [owner, setOwner] = useState("");
  const [start, setStart] = useState("");
  const filtered = state.tasks.filter(task => (!status || status === task.status)
    && (!owner || owner === (task.owner ?? "unassigned"))
    && (!start || task.status === "ready" && task.start_blockers !== undefined
      && (start === "clear" ? !task.start_blockers.length : task.start_blockers.length > 0)));
  return <>
    <div className="section-toolbar">
      <div className="filter-row">
        <label>Status<select value={status} onChange={(event) => {setStatus(event.target.value); setStart("");}}>
          <option value="">All statuses</option>
          {taskStates.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select></label>
        <label>Owner<select value={owner} onChange={(event) => setOwner(event.target.value)}>
          <option value="">Everyone</option><option value="unassigned">Unassigned</option>
          {state.agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
        </select></label>
        <label>Start checks<select value={start} onChange={event => {setStart(event.target.value); if (event.target.value) setStatus("ready");}}>
          <option value="">All</option><option value="clear">Ready · clear</option><option value="waiting">Ready · waiting</option>
        </select></label>
      </div>
      <div className="button-row">
        <button className="button" aria-pressed={board} onClick={() => setBoard(!board)}>Board view</button>
        <button className="button button-primary" onClick={create}>New task</button>
      </div>
    </div>
    {board ? <div className="work-board">
      {taskStates.filter(value => !status || status === value).map(value => {
        const items = filtered.filter(task => task.status === value);
        return <section key={value} className="work-lane">
          <h2><StateTag state={value}/> <span>{items.length}</span></h2>
          {items.map(item => <button className="work-item" key={item.id} onClick={() => open(item)}>
            <strong>{item.title}</strong>
            <StartBlockers task={item} state={state}/>
            {item.status === "blocked" && <span className="warning-text">{item.blocker}</span>}
            <span>{person(state.agents,item.owner)} · {label(item.priority)}</span>
            {item.dependencies.length > 0 && <small>{item.dependencies.filter(id => !state.tasks.some(t => t.id === id && t.status === "done")).length} open dependencies</small>}
          </button>)}
          {!items.length && <p className="muted">No tasks</p>}
        </section>;
      })}
    </div> : <div className="panel">
      <div className="task-head" aria-hidden="true"><span>Task</span><span>Owner</span><span>Priority</span><span>Status</span></div>
      {state.tasks.length ? <TaskRows state={state} tasks={filtered} open={open} /> : <Empty>There are no tasks in this project. Create a task to assign work.</Empty>}
    </div>}
  </>;
}

export function TaskEditor({ task, state, onClose, onReload, save }: {
  task?: Task; state: Snapshot; onClose: () => void; onReload: (task: Task) => void; save: Mutation;
}) {
  const [status, setStatus] = useState<TaskStatus>(task?.status ?? "backlog");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const current = task ? state.tasks.find((candidate) => candidate.id === task.id) : undefined;
  const newerVersion = current && current.revision !== task?.revision ? current : undefined;
  const [work, setWork] = useState(() => workDefaults(task));
  const edit = (patch: Partial<WorkSpec>) => setWork(previous => ({...previous, ...patch}));
  const [owner, setOwner] = useState(task?.owner ?? "");
  const lead = state.actor.role === "admin" || state.actor.agent_id === "vihaan-orchestrator";
  const reassign = Boolean(task?.owner && task.owner !== owner);
  const accepting = status === "done" && task?.status === "review" && task.review_required;
  const locked = Boolean(task && (state.runs.some((run) => run.task_id === task.id && ["active", "uncertain"].includes(run.state))
    || !["backlog", "ready", "blocked"].includes(task.status) || task.owner && !lead));
  const allowed = task ? [task.status, ...nextStates[task.status]] : ["backlog", "ready"] as const;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (newerVersion) return;
    const data = new FormData(event.currentTarget);
    const update = accepting ? {
      status, revision: task.revision, completion_summary: data.get("completion_summary"), verification: data.get("verification"),
    } : {
      ...Object.fromEntries(data),
      ...work,
      paths: cleanPaths(work.paths),
      status,
      owner: locked ? undefined : owner || null,
      commits: String(data.get("commits") ?? "").split(/\s+/).filter(Boolean),
      revision: task?.revision,
    };
    setBusy(true);
    setError("");
    try {
      await save(task ? `/api/tasks/${encodeURIComponent(task.id)}` : "/api/tasks", task ? "PATCH" : "POST", update);
      onClose();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to save task.");
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={task ? "Edit task" : "New task"} onClose={() => { if (!busy) onClose(); }} closeDisabled={busy}>
    <form onSubmit={submit} className="dialog-body">
      {task && <p className="id-line"><code>{task.id}</code><span>Updated <Stamp value={task.updated_at}/></span></p>}
      {task && <TaskLinks task={task} onClose={onClose}/>}
      {task && <StartBlockers task={task} state={state}/>}
      {task?.reassignments?.length ? <details>
        <summary>Assignment history ({task.reassignments.length})</summary>
        <ol className="work-transfer-history">
          {task.reassignments.map(transfer => <li key={transfer.revision}>
            <strong>{person(state.agents, transfer.previous_owner)} → {person(state.agents, transfer.new_owner)}</strong>
            <p>{transfer.reason}</p><p>Snapshot <code>{transfer.snapshot}</code></p>
            <small className="muted">Revision {transfer.revision} · {person(state.agents, transfer.by)} · <Stamp value={transfer.at}/></small>
          </li>)}
        </ol>
      </details> : null}
      {newerVersion ? <Notice tone="error" message="This task changed while you were editing. Loading the current version will discard your unsaved edits."/>
        : error && <Notice tone="error" message={error}/>}
      <fieldset disabled={busy} className="form-fields">
        <label>Title<input name="title" disabled={accepting} required maxLength={180} defaultValue={task?.title} /></label>
        <label>Objective<textarea disabled={accepting} name="objective" rows={2} defaultValue={task?.objective}/></label>
        <div className="form-grid form-grid-three">
          <label>Owner<select name="owner" disabled={locked} value={owner} onChange={event => setOwner(event.target.value)}>
            <option value="">Unassigned</option>{state.agents.map((agent) => <option value={agent.id} key={agent.id}>{agent.name}{agent.unavailable ? " (unavailable)" : agent.paused ? " (paused)" : ""}</option>)}
          </select></label>
          <label>Priority<select disabled={accepting} name="priority" defaultValue={task?.priority ?? "normal"}>
            {priorities.map((value) => <option key={value} value={value}>{label(value)}</option>)}
          </select></label>
          <label>Status<select value={status} onChange={(event) => setStatus(event.target.value as TaskStatus)}>
            {allowed.map((value) => <option key={value} value={value}>{label(value)}</option>)}
          </select></label>
        </div>
        {locked && !accepting && <p className="muted">{task && ["done","cancelled"].includes(task.status)
          ? "Closed work retains its assignment."
          : task?.owner && !lead ? "Only the lead or administrator can transfer assigned work."
          : "Finish any active run and move this task to blocked or ready before reassignment."}</p>}
        {accepting && <Notice message="An independent reviewer must approve this revision first. Only completion evidence will be saved. Choose Review to edit the task and request another review."/>}
        {reassign && <fieldset className="form-fields work-transfer">
          <legend>Transfer from {person(state.agents, task?.owner)} to {person(state.agents, owner)}</legend>
          <p>Confirm the previous owner has stopped editing. Share a commit or an accessible working-tree snapshot before handing over.</p>
          <label>Reason for transfer<textarea name="reassign_reason" rows={2} required maxLength={500}/></label>
          <label>Handoff commit or working-tree snapshot reference<input name="reassign_snapshot" required maxLength={500}/></label>
        </fieldset>}
        <fieldset disabled={accepting} className="form-fields">
          <WorkDetails state={state} work={work} edit={edit} task={task}/>
          <label>Scope<textarea name="scope" rows={2} defaultValue={task?.scope}/></label>
          <label>Acceptance criteria<textarea name="acceptance_criteria" rows={2} defaultValue={task?.acceptance_criteria}/></label>
          <label htmlFor="task-blocker">Blocker{status === "blocked" ? " (required)" : ""}</label>
          <textarea id="task-blocker" name="blocker" rows={2} required={status === "blocked"} defaultValue={task?.blocker}/>
          <ExistingDependencies state={state} work={work} edit={edit} exclude={task?.id}/>
        </fieldset>
        <details open={status === "done" || undefined}>
          <summary>Revision and completion evidence</summary>
          {work.review_required && <small className="muted">Record the full commit hash and review the exact revision before marking it done.</small>}
          <div className="form-fields detail-fields">
            <label>Base commit<input disabled={accepting} name="base_commit" defaultValue={task?.base_commit}/></label>
            <label>Completion summary<textarea name="completion_summary" rows={2} required={status === "done"} defaultValue={task?.completion_summary}/></label>
            <label>Commit SHAs or GitHub links <small className="muted">(one per line)</small><textarea disabled={accepting} name="commits" rows={2} defaultValue={task?.commits.join("\n")}/></label>
            {Boolean(task?.commits.length) && <ul className="commit-list">{task?.commits.map((commit, index) => {
              const href = githubLink(commit);
              return <li key={index}>{href ? <a href={href} target="_blank" rel="noreferrer">{commit}</a> : <code>{commit}</code>}</li>;
            })}</ul>}
            <label>Verification evidence<textarea name="verification" rows={2} required={status === "done"} defaultValue={task?.verification}/></label>
          </div>
        </details>
      </fieldset>
      <div className="dialog-actions">
        <button className="button" type="button" disabled={busy} onClick={onClose}>Cancel</button>
        {newerVersion ? <button className="button button-primary" type="button" onClick={() => onReload(newerVersion)}>Load current version</button>
          : <button className="button button-primary" type="submit" disabled={busy}>{busy ? "Saving…" : task ? "Save task" : "Create task"}</button>}
      </div>
    </form>
  </Modal>;
}

function TaskLinks({task, onClose}: {task: Task; onClose: () => void}) {
  return <div className="button-row">
    <FileLink project={task.project_id} kind="task" id={task.id} onOpen={onClose}/>
    <a href={`#reviews?task=${encodeURIComponent(task.id)}`} onClick={onClose}>Reviews for this task</a>
  </div>;
}
