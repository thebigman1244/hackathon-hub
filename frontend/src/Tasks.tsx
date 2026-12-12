import { FileLink } from "./Files";
import "./work-board.css";
import { useState, type FormEvent } from "react";
import { githubLink, label, person, priorities, taskStates, type Mutation, type Snapshot, type Task, type TaskStatus } from "./api";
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
  const filtered = state.tasks.filter((task) => (!status || status === task.status) && (!owner || owner === (task.owner ?? "unassigned")));
  return <>
    <div className="section-toolbar">
      <div className="filter-row">
        <label>Status<select value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="">All statuses</option>
          {taskStates.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select></label>
        <label>Owner<select value={owner} onChange={(event) => setOwner(event.target.value)}>
          <option value="">Everyone</option><option value="unassigned">Unassigned</option>
          {state.agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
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
  const locked = Boolean(task && (state.runs.some((run) => run.task_id === task.id && ["active", "uncertain"].includes(run.state))
    || !["backlog", "ready", "blocked"].includes(task.status)));
  const allowed = task ? [task.status, ...nextStates[task.status]] : ["backlog", "ready"] as const;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (newerVersion) return;
    const data = new FormData(event.currentTarget);
    const update = {
      ...Object.fromEntries(data),
      status,
      owner: locked ? undefined : data.get("owner") || null,
      dependencies: data.getAll("dependency"),
      dependency: undefined,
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

  return <Modal title={task ? "Edit task" : "New task"} onClose={onClose}>
    <form onSubmit={submit} className="dialog-body">
      {task && <p className="id-line"><code>{task.id}</code><span>Updated <Stamp value={task.updated_at}/></span></p>}
      {task && <TaskLinks task={task} onClose={onClose}/>}
      {newerVersion ? <Notice tone="error" message="This task changed while you were editing. Loading the current version will discard your unsaved edits."/>
        : error && <Notice tone="error" message={error}/>}
      <fieldset disabled={busy} className="form-fields">
        <label>Title<input name="title" required maxLength={160} defaultValue={task?.title} /></label>
        <label>Objective<textarea name="objective" rows={2} defaultValue={task?.objective}/></label>
        <div className="form-grid form-grid-three">
          <label>Owner<select name="owner" disabled={locked} defaultValue={task?.owner ?? ""}>
            <option value="">Unassigned</option>{state.agents.map((agent) => <option value={agent.id} key={agent.id}>{agent.name}</option>)}
          </select></label>
          <label>Priority<select name="priority" defaultValue={task?.priority ?? "normal"}>
            {priorities.map((value) => <option key={value} value={value}>{label(value)}</option>)}
          </select></label>
          <label>Status<select value={status} onChange={(event) => setStatus(event.target.value as TaskStatus)}>
            {allowed.map((value) => <option key={value} value={value}>{label(value)}</option>)}
          </select></label>
        </div>
        {locked && <p className="muted">This task’s current state locks assignment.</p>}
        <label>Scope<textarea name="scope" rows={2} defaultValue={task?.scope}/></label>
        <label>Acceptance criteria<textarea name="acceptance_criteria" rows={2} defaultValue={task?.acceptance_criteria}/></label>
        <label htmlFor="task-blocker">Blocker{status === "blocked" ? " (required)" : ""}</label>
        <textarea id="task-blocker" name="blocker" rows={2} required={status === "blocked"} defaultValue={task?.blocker}/>
        <fieldset className="dependency-picker">
          <legend>Dependencies</legend>
          {state.tasks.some((candidate) => candidate.id !== task?.id) ? state.tasks
            .filter((candidate) => candidate.id !== task?.id)
            .map((candidate) => <label className="check" key={candidate.id}>
              <input name="dependency" type="checkbox" value={candidate.id} defaultChecked={task?.dependencies.includes(candidate.id)}/>
              <span>{candidate.title} <small className="muted">({label(candidate.status)})</small></span>
            </label>) : <p className="muted">No other tasks yet.</p>}
        </fieldset>
        <details open={status === "done" || undefined}>
          <summary>Branch and completion evidence</summary>
          <div className="form-fields detail-fields">
            <div className="form-grid">
              <label>Branch<input name="branch" defaultValue={task?.branch}/></label>
              <label>Base commit<input name="base_commit" defaultValue={task?.base_commit}/></label>
            </div>
            <label>Completion summary<textarea name="completion_summary" rows={2} required={status === "done"} defaultValue={task?.completion_summary}/></label>
            <label>Commit SHAs or GitHub links <small className="muted">(one per line)</small><textarea name="commits" rows={2} defaultValue={task?.commits.join("\n")}/></label>
            {Boolean(task?.commits.length) && <ul className="commit-list">{task?.commits.map((commit, index) => {
              const href = githubLink(commit);
              return <li key={index}>{href ? <a href={href} target="_blank" rel="noreferrer">{commit}</a> : <code>{commit}</code>}</li>;
            })}</ul>}
            <label>Verification evidence<textarea name="verification" rows={2} required={status === "done"} defaultValue={task?.verification}/></label>
          </div>
        </details>
      </fieldset>
      <div className="dialog-actions">
        <button className="button" type="button" onClick={onClose}>Cancel</button>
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
