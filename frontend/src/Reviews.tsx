import { useEffect, useState, type FormEvent } from "react";
import { api, githubLink, label, person, url, type Snapshot, type Task } from "./api";
import { Empty, Notice, Stamp, StateTag } from "./common";
import { FileLink } from "./Files";
import { Venice } from "./Venice";
import "./reviews.css";

type Row = {
  id: string; task_id: string; revision: string; task_revision: number; reviewer: string; requested_by: string; author?: string;
  branch: string; repo_url: string; material_sha256: string; created_at: string; stale: boolean;
  disposition: "pending" | "approved" | "rejected" | "changes_requested"; follow_up: string | null;
};
type Review = Row & {
  material: string; acceptance_criteria?: string; paths?: string[]; interface_version?: string;
  findings: { source: "venice" | "human"; author: string; at: string; model?: string; text: string;
    severity?: string; path?: string; line?: number }[];
  decision: { actor: string; note: string; at: string } | null;
};
type Submit = (suffix: string, body: object, message: string, form?: HTMLFormElement) => void;

const reviewers = ["jayus-reviewer", "bryce-backend", "nicholas-frontend"];

function implementationAuthor(task: Task) {
  const revision = task.commits.at(-1)?.toLowerCase();
  return (revision && task.commit_owners?.[revision]) || task.owner;
}

function requestable(state: Snapshot, task: Task) {
  const actor = state.actor.agent_id;
  return !!actor && !!implementationAuthor(task) && [task.owner, "bryce-backend", "vihaan-orchestrator"].includes(actor)
    && task.status !== "cancelled" && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/i.test(task.commits.at(-1) ?? "");
}

function RequestForm({ state, post, linked }: { state: Snapshot; post: Submit; linked?: Task }) {
  const tasks = (linked ? [linked] : state.tasks).filter(task => requestable(state, task));
  const [target, setTarget] = useState<{ id: string; revision: string } | undefined>(() => linked && tasks.length ? { id: linked.id, revision: linked.commits.at(-1)!.toLowerCase() } : undefined);
  const current = tasks.find(t => t.id === target?.id);
  const changed = target && target.revision !== current?.commits.at(-1)?.toLowerCase();
  const eligible = current ? reviewers.filter(id => id !== current.owner && id !== implementationAuthor(current)) : [];
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current || !target || changed || !eligible.length) return;
    const fields = new FormData(event.currentTarget);
    post("", { task_id: target.id, revision: target.revision, reviewer: fields.get("reviewer"),
      material: fields.get("material") }, "Review requested.", event.currentTarget);
  }
  return <details className="panel dialog-body">
    <summary>Request a review</summary>
    <p className="muted">Record an implementation owner and full commit SHA on your <a href="#tasks">task</a>. Its author and current owner cannot review it.</p>
    <form className="form-fields" onSubmit={submit} onReset={() => setTarget(undefined)}>
      <div className="form-grid">
        <label>Task<select required value={changed ? "" : target?.id || ""} onChange={e => {
          const task = tasks.find(t => t.id === e.target.value);
          setTarget(task ? { id: task.id, revision: task.commits.at(-1)!.toLowerCase() } : undefined);
        }}>
          <option value="">Choose a task</option>
          {tasks.map(t => <option key={t.id} value={t.id}>{t.title} · {t.commits.at(-1)?.slice(0,10)}</option>)}
        </select></label>
        <label>Independent reviewer<select key={current?.id + eligible.join()} name="reviewer" required disabled={!current || !!changed}>
          {!current && <option value="">Choose a task first</option>}
          {eligible.map(id => <option key={id} value={id}>{person(state.agents, id)}</option>)}
        </select></label>
      </div>
      {changed ? <Notice message="The commit changed. Select the task again and check the excerpt."/> : <code>{target?.revision}</code>}
      {current && !changed && <p>Implementation by {person(state.agents, implementationAuthor(current))}</p>}
      <label>Patch or excerpt from this revision<textarea name="material" rows={6} maxLength={32000} required/></label>
      <p className="muted">Everyone in the project can read this. Exclude tokens, credentials and private data.</p>
      <div><button className="button button-primary" disabled={!target || !!changed}>Request review</button></div>
    </form>
  </details>;
}

function Evidence({ row, state }: { row: Review; state: Snapshot }) {
  const link = row.repo_url && githubLink(row.repo_url + "/commit/" + row.revision);
  return <>
    <div className="id-line"><code>{row.id}</code><Stamp value={row.created_at}/></div>
    {row.author && <p>Implementation by {person(state.agents,row.author)}</p>}
    <p>Requested by {person(state.agents,row.requested_by,state.actor)} · Assigned to {person(state.agents,row.reviewer)}</p>
    <p><code>{row.branch || "No branch recorded"} · {row.revision}</code></p>
    {link ? <a href={link} target="_blank" rel="noreferrer">Inspect this commit on GitHub</a> :
      <p>Inspect in the project checkout with <code>git show {row.revision}</code>.</p>}
    <FileLink project={state.project.id} kind="review" id={row.id}/>
    <h3>Acceptance at review request</h3>
    <p className="preserve">{row.acceptance_criteria || "No acceptance criteria recorded for this review."}</p>
    {row.interface_version && <p>Interface <code>{row.interface_version}</code></p>}
    {!!row.paths?.length && <p>Declared paths <code>{row.paths.join(", ")}</code></p>}
    <h3>Submitted excerpt</h3>
    <p className="muted">Compare the excerpt with Git. The Hub hashes the submitted text and cannot confirm it matches the commit.</p>
    <pre className="review-excerpt" tabIndex={0}>{row.material}</pre>
    <code>SHA-256 {row.material_sha256}</code>
    <h3>Findings</h3>
    {!row.findings.length && <p className="muted">No findings recorded.</p>}
    {row.findings.map((f,i) => <article className="review-entry" key={i}>
      <div className="id-line">
        <strong>{f.source === "venice" ? "Venice advisory · " + f.model : label(f.severity || "info") + " · " + f.author}</strong>
        <Stamp value={f.at}/>
      </div>
      {f.path && <code>{f.path}:{f.line}</code>}
      <p className="preserve">{f.text}</p>
    </article>)}
  </>;
}

function HumanReview({ row, post }: { row: Review; post: Submit }) {
  function finding(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    post("/" + row.id + "/findings", { path: data.get("path"), line: Number(data.get("line")),
      severity: data.get("severity"), text: data.get("text") }, "Finding recorded.", event.currentTarget);
  }
  function decide(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    post("/" + row.id + "/decision", { disposition: data.get("disposition"), note: data.get("note"),
      inspected_revision: row.revision, finding_count: row.findings.length }, "Decision recorded.");
  }
  return <>
    <details>
      <summary>Add a line finding</summary>
      <form className="form-fields" onSubmit={finding}>
        <div className="form-grid form-grid-three">
          <label>File path<input required name="path" maxLength={180}/></label>
          <label>Line<input type="number" name="line" min={1} max={10000000} required/></label>
          <label>Severity<select name="severity" required defaultValue="">
            <option value="" disabled>Choose severity</option>
            {["critical","high","medium","low","info"].map(s => <option value={s} key={s}>{label(s)}</option>)}
          </select></label>
        </div>
        <label>Issue and proposed fix<textarea name="text" required maxLength={4000}/></label>
        <div><button className="button">Record finding</button></div>
      </form>
    </details>
    <form className="form-fields review-entry" onSubmit={decide}>
      <h3>Human decision</h3>
      <p>Records your review only. Tests, task acceptance, merging and deployment remain separate.</p>
      <label>Decision<select name="disposition" required defaultValue="">
        <option value="" disabled>Choose a decision</option>
        <option value="approved">Approve</option><option value="changes_requested">Request changes</option>
        <option value="rejected">Reject</option>
      </select></label>
      <label>Reason and next steps<textarea name="note" required maxLength={4000}/></label>
      <label className="check" key={row.findings.length}><input type="checkbox" required/>I inspected this commit and the current findings. I did not author this change.</label>
      <div><button className="button button-primary">Record decision</button></div>
    </form>
  </>;
}

export function Reviews({ state }: { state: Snapshot }) {
  const fromHash = () => new URLSearchParams(location.hash.split("?")[1]).get("task");
  const [taskID, setTaskID] = useState(fromHash);
  useEffect(() => {
    const changed = () => setTaskID(fromHash());
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  const linked = state.tasks.find(t => t.id === taskID);
  return <Queue key={state.project.id + state.actor.id + taskID} state={state} linked={linked}/>;
}

function Queue({ state, linked }: { state: Snapshot; linked?: Task }) {
  const [rows, setRows] = useState<Row[]>();
  const [row, setRow] = useState<Review>();
  const [selected, select] = useState("");
  const [filter, setFilter] = useState(!linked && state.actor.agent_id === "jayus-reviewer" ? "mine" : "all");
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [running, setRunning] = useState(false);
  const [tick, refresh] = useState(0);
  const project = state.project.id;
  const actor = state.actor.agent_id;
  const signal = state.events.filter(e => /^(task|review|project)\./.test(e.kind)).reduce((n,e) => Math.max(n,e.id),0);
  useEffect(() => {
    const abort = new AbortController();
    const get = <T,>(suffix: string) => api<T>(url("/api/reviews" + suffix, project),"GET",undefined,abort.signal);
    void Promise.all([get<Row[]>(""), selected ? get<Review>("/" + selected) : undefined]).then(([list, detail]) => {
      if (!abort.signal.aborted) { setRows(list); setRow(detail); setReadError(""); }
    }).catch(e => { if (!abort.signal.aborted) setReadError(e.message); });
    return () => abort.abort();
  }, [signal, project, selected, tick]);
  const post: Submit = async (suffix,body,success,form) => {
    if (busy) return;
    setBusy(true); setMessage(""); setError("");
    try {
      const result = await api<Review>(url("/api/reviews" + suffix,project),"POST",body,undefined,undefined,state.actor.id);
      form?.reset(); setMessage(success); select(result.id); setRow(result);
      if (!suffix) setFilter("all");
    } catch (e) { setError(e instanceof Error ? e.message : "Review update failed"); }
    finally { setBusy(false); refresh(n => n+1); }
  };
  const title = (r: Row) => state.tasks.find(t => t.id === r.task_id)?.title || r.task_id;
  const visible = rows?.filter(r => !linked || r.task_id === linked.id).filter(r => filter === "all" || (!r.stale && r.disposition === "pending" && (filter === "open" || r.reviewer === actor)));
  const current = row?.id === selected ? row : undefined;
  const assigned = current && current.reviewer === actor && !current.stale;

  return <>
    {readError && <Notice tone="error" message={"Review data may be stale. " + readError}/>}
    {error && <Notice tone="error" message={error}/>}
    {busy && <p role="status">Saving review…</p>}
    {message && <Notice tone="success" message={message}/>}
    <fieldset disabled={busy || running} className="form-fields">
      {linked && <div className="id-line"><strong>Reviews for {linked.title}</strong><a href="#reviews">Clear task filter</a></div>}
      <RequestForm state={state} post={post} linked={linked}/>
      <div className="review-queue">
        <section className="panel">
          <div className="panel-header">
            <label>Queue<select value={filter} onChange={e => setFilter(e.target.value)}>
              <option value="mine">Assigned to me · open</option><option value="open">All open</option><option value="all">All reviews</option>
            </select></label>
            <button className="button" onClick={() => refresh(n => n+1)}>Refresh</button>
          </div>
          {!rows && !readError && <p role="status">Loading reviews…</p>}
          {visible?.length === 0 && <Empty>No reviews in this queue.</Empty>}
          {visible?.map(r => <button key={r.id} className="review-item" aria-current={r.id === selected} onClick={() => {
            select(r.id); setError(""); setMessage("");
          }}>
            <strong>{title(r)}</strong>
            <span>{person(state.agents,r.reviewer)} · <code>{r.revision.slice(0,10)}</code></span>
            <span>{r.stale && "Stale · "}{label(r.disposition)}</span>
          </button>)}
        </section>
        <section className="panel" key={selected}>
          {!selected ? <Empty>Select a review to inspect its revision, findings and decision.</Empty> :
            !current ? !readError && <p role="status">Loading review…</p> :
            <>
              <div className="panel-header"><h2>{title(current)}</h2><StateTag state={current.disposition}/></div>
              <fieldset className="dialog-body" disabled={!!readError}>
                {current.stale && <Notice message="Check authorship, reviewer independence, task version and repository. Request a fresh review before acting."/>}
                <Evidence row={current} state={state}/>
                {current.decision && <>
                  <h3>Human decision · {label(current.disposition)}</h3>
                  <p>{current.decision.actor} · <Stamp value={current.decision.at}/></p>
                  <p className="preserve">{current.decision.note}</p>
                  {current.follow_up ? <a href="#tasks">Follow-up task · {current.follow_up}</a> :
                    assigned && current.disposition !== "approved" && <button className="button"
                      onClick={() => post("/" + current.id + "/follow-up",{},"Added an unassigned task to the backlog.")}>Create backlog follow-up</button>}
                </>}
                {assigned && current.disposition === "pending" && <>
                  <Venice state={state} review={current} onRunning={setRunning} onSaved={() => refresh(n => n+1)}/>
                  <HumanReview row={current} post={post}/>
                </>}
              </fieldset>
            </>}
        </section>
      </div>
    </fieldset>
  </>;
}
