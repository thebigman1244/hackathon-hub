import { label, person, workKinds, type Snapshot, type Task, type WorkKind } from "./api";
import "./work-details.css";

export type WorkSpec = {
  paths: string[];
  kind: WorkKind;
  branch: string;
  interface_version: string;
  dependencies: string[];
  review_required: boolean;
};

export function workDefaults(task?: Partial<Task>): WorkSpec {
  return {
    paths: task?.paths ?? [],
    kind: task?.kind ?? "feature",
    branch: task?.branch ?? "",
    interface_version: task?.interface_version ?? "",
    dependencies: task?.dependencies ?? [],
    review_required: task ? Boolean(task.review_required) : true,
  };
}

export function cleanPaths(paths: string[]) {
  return [...new Set(paths.map(path => path.trim()).filter(Boolean))];
}

export function setChecked<T>(values: T[], value: T, checked: boolean) {
  return checked ? [...values, value] : values.filter(item => item !== value);
}

export function overlap(first: string[], second: string[]) {
  const normalize = (path: string) => path.normalize("NFC").trim().replace(/\/+$/, "").toLowerCase();
  const others = second.map(normalize).filter(Boolean);
  return first.map(normalize).some(a => a && others.some(b =>
    a === b || a.startsWith(b + "/") || b.startsWith(a + "/")));
}

export function WorkDetails({ state, work, edit, task }: {
  state: Snapshot; work: WorkSpec; edit: (patch: Partial<WorkSpec>) => void; task?: Task;
}) {
  const canWaive = state.actor.role === "admin" || state.actor.agent_id === "vihaan-orchestrator";
  const active = state.tasks.filter(t => t.id !== task?.id && t.status === "in_progress"
    && (overlap(work.paths, t.paths ?? []) ||
      (work.branch.trim() && t.branch?.trim().toLowerCase() === work.branch.trim().toLowerCase())));
  const paths = cleanPaths(work.paths);
  return <>
    <div className="form-grid">
      <label>Work type<select value={work.kind} onChange={event => edit({ kind: event.target.value as WorkKind })}>
        {workKinds.map(kind => <option key={kind} value={kind}>{label(kind)}</option>)}
      </select></label>
      <label>Interface version<input maxLength={120} value={work.interface_version}
        onChange={event => edit({interface_version: event.target.value})} placeholder="e.g. search-api v2"/></label>
    </div>
    <div className="form-grid">
      <label>Branch<input maxLength={task ? undefined : 160} value={work.branch} onChange={event => edit({branch: event.target.value})}
        placeholder="e.g. feature/search-results"/>
        <small className="muted">Create a separate task branch in Git.</small></label>
      <label>Expected paths<textarea value={work.paths.join("\n")} rows={2}
        onChange={event => edit({paths: event.target.value.split("\n")})}/>
        <small className={paths.length > 30 ? "warning-text" : "muted"}>One relative file or folder per line, up to 30. No wildcards.</small></label>
    </div>
    {active.length > 0 && <p className="warning-text" role="status">
      Editing overlap with {active.map(t => t.title + " (" + person(state.agents, t.owner) + ")").join(", ")}.
      Split the paths or wait for a handoff.
    </p>}
    <label className="check"><input type="checkbox" checked={work.review_required}
      disabled={Boolean(task?.review_required && !canWaive)}
      onChange={event => edit({review_required: event.target.checked})}/>
      Require independent review before completion</label>
  </>;
}

function downstream(tasks: Task[], exclude: string | undefined) {
  const seen = new Set<string>();
  if (!exclude) return seen;
  const dependents = new Map<string, string[]>();
  for (const task of tasks) {
    for (const id of task.dependencies) {
      const children = dependents.get(id) ?? [];
      children.push(task.id);
      dependents.set(id, children);
    }
  }
  const pending = [exclude];
  while (pending.length) {
    const id = pending.pop()!;
    if (seen.has(id)) continue;
    seen.add(id);
    pending.push(...(dependents.get(id) ?? []));
  }
  return seen;
}

export function ExistingDependencies({ state, work, edit, exclude }: {
  state: Snapshot; work: WorkSpec; edit: (patch: Partial<WorkSpec>) => void; exclude?: string;
}) {
  const candidates = state.tasks.filter(task => task.id !== exclude
    && (work.dependencies.includes(task.id) || !["cancelled", "done"].includes(task.status)));
  if (!candidates.length) return null;
  const wouldCycle = downstream(state.tasks, exclude);
  return <details className="work-dependencies">
    <summary>Existing dependencies · {work.dependencies.length} selected</summary>
    <fieldset className="dependency-picker">
      <legend>Complete these tasks first</legend>
      {candidates.map(candidate => <label className="check" key={candidate.id}>
        <input type="checkbox" checked={work.dependencies.includes(candidate.id)}
          disabled={!work.dependencies.includes(candidate.id) && (wouldCycle.has(candidate.id) || work.dependencies.length >= 50)}
          onChange={event => edit({dependencies: setChecked(work.dependencies, candidate.id, event.target.checked)})}/>
        <span>{candidate.title} <small className="muted">{label(candidate.status)} · {person(state.agents, candidate.owner)}
          {wouldCycle.has(candidate.id) && " · Depends on this task"}</small></span>
      </label>)}
    </fieldset>
  </details>;
}

export function StartBlockers({task, state}: {task: Task; state: Snapshot}) {
  if (task.status !== "ready" || !task.start_blockers?.length) return null;
  const reasons = task.start_blockers.map(reason =>
    reason.replace(/\btask_[a-zA-Z0-9_-]+\b/g, id => state.tasks.find(t => t.id === id)?.title ?? id));
  return <span className="work-wait warning-text">{reasons.join(" · ")}</span>;
}
