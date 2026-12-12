import { label, type Agent, type Snapshot, type Task } from "./api";
import { Stamp, StateTag } from "./common";
import { useReading } from "./Operations";
import { setupKey } from "./Setup";
import type { Center } from "./setupTypes";

type Review = { id: string; task_id: string; revision: string; reviewer: string; disposition: string; stale: boolean };
type PersonalProvider = {
  available: boolean; enabled: boolean; configured: boolean;
  last_error: string | null; verified_at: string | null;
};
type Props = { state: Snapshot; agent: Agent; openTask: (task: Task) => void };

function PersonalVenice({ state }: { state: Snapshot }) {
  const { value, fallback } = useReading<PersonalProvider>(state.project.id, "/api/venice", undefined, state.actor.id);
  return <div>
    <a href="#settings">Optional Venice</a> · {!value ? fallback :
      !value.available ? "Unavailable" : !value.configured ? "No key configured" :
      !value.enabled ? "Disabled" : value.last_error ? "Check settings" :
      value.verified_at ? <>Verified <Stamp value={value.verified_at}/></> : "Verification pending"}
  </div>;
}

function Readiness({ state, agent }: Pick<Props, "state" | "agent">) {
  const isSelf = state.actor.agent_id === agent.id;
  const canRead = isSelf || state.actor.role === "admin";
  const changed = state.events.reduce((n, e) => /^(setup|skills|project)\./.test(e.kind) ? Math.max(n, e.id) : n, 0);
  const { value, fallback } = useReading<Center>(state.project.id, canRead ? "/api/setup" : null, changed, state.actor.id);
  if (!canRead) return <p className="muted">Device setup is private to this teammate.</p>;
  if (!value) return fallback;
  if (!isSelf) {
    const member = value.team.find(m => m.agent_id === agent.id);
    return <p>{member ? <>{member.verified} / {member.required} required checks verified · {label(member.status)}</> : "No readiness summary available."}</p>;
  }
  let selected = "";
  try { selected = localStorage.getItem(setupKey(state)) || ""; } catch { /* Choose a device in Setup instead. */ }
  const device = value.devices.find(d => d.id === selected && !d.revoked);
  if (!device) return <a href="#setup">Start setup or choose a device</a>;
  const actions = device.requirements.filter(r => r.required && r.status !== "verified");
  const skills = device.requirements.filter(r => ["saver", "ponytail", "rtk", "graphify", "caveman", "ecc"].includes(r.id));
  return <>
    <p><a href="#setup">{device.name}</a> · {label(device.status)}</p>
    {actions.length > 0 && <details>
      <summary>{actions.length} required {actions.length === 1 ? "action" : "actions"}</summary>
      <ul>{actions.map(r => <li key={r.id}><strong>{r.title}</strong> · {r.action || label(r.status)}</li>)}</ul>
    </details>}
    <p><a href="#tools">Skills</a> · {skills.length ? skills.map(s => s.title + " (" + label(s.status) + ")").join(", ") : "No optional skills selected"}</p>
  </>;
}

export function MemberDetails({ state, agent, openTask }: Props) {
  const changed = state.events.reduce((n, e) => /^(review|task|project)\./.test(e.kind) ? Math.max(n, e.id) : n, 0);
  const { value, fallback } = useReading<Review[]>(state.project.id, "/api/reviews", changed, state.actor.id);
  const queue = value?.filter(r => r.reviewer === agent.id && !r.stale && r.disposition === "pending");
  const owned = state.tasks.filter(t => t.owner === agent.id && !["done", "cancelled"].includes(t.status));
  const provider = ["bryce-backend", "jayus-reviewer"].includes(agent.id);
  return <div className="member-detail">
    <section>
      <h4>Assigned work · {owned.length}</h4>
      {owned.map(task => <div key={task.id}>
        <button type="button" className="text-button" onClick={() => openTask(task)}>{task.title}</button>{" "}
        <StateTag state={task.status}/>
        {(task.branch || task.commits.length > 0) && <p><code>{task.branch || "Branch unreported"} · {task.commits.at(-1) || "No commit"}</code></p>}
      </div>)}
      {agent.git?.observed_at ? <div>Last Git report <Stamp value={agent.git.observed_at}/>
        <p><code>{agent.git.branch || "Branch unreported"} · {agent.git.latest_commit || "Commit unreported"}</code></p>
        {agent.git.dirty && <span className="warning-text">Uncommitted changes reported</span>}
      </div> : <p className="muted">No Git report received.</p>}
    </section>
    <section>
      <h4><a href="#reviews">Open reviews</a>{queue && " · " + queue.length}</h4>
      {!queue ? fallback : queue.length ? queue.map(r => <div key={r.id}>
        <a href={"#reviews?task=" + encodeURIComponent(r.task_id)}>{state.tasks.find(t => t.id === r.task_id)?.title || r.task_id}</a>
        <p><code>{r.revision.slice(0, 12)}</code></p>
      </div>) : <p className="muted">No current revisions awaiting review.</p>}
    </section>
    <section>
      <h4>Session and setup</h4>
      {agent.native_activity?.at ? <p>Last native report <Stamp value={agent.native_activity.at}/></p> : <p className="muted">No native session report received.</p>}
      <Readiness state={state} agent={agent}/>
      {provider && (state.actor.agent_id === agent.id ? <PersonalVenice state={state}/> : <p className="muted">Optional Venice status is private.</p>)}
    </section>
  </div>;
}
