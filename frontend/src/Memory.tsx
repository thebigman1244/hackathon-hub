import { useEffect, useState, type FormEvent } from "react";
import { api, url, type Snapshot } from "./api";
import { Empty, Modal, Notice, Stamp } from "./common";

const topics = ["LessonsLearned", "ReusableComponents", "Strategies", "Handoffs"];
const categories = [...topics, "Projects", "Architectures", "Reviews", "Decisions", "Checkpoints", "Retrospectives"];
const questions = ["What worked?", "What failed?", "Why did failures occur?", "Which approaches were effective?", "What could be reused?", "What should change next time?"];
const readable = (topic: string) => topic.replace(/([a-z])([A-Z])/g, "$1 $2");
type Note = {
  id: string; latest_id: string; project_id: string; project_name: string; category: string; title: string;
  body: string; at: string; source: string; revision: string; author: string; version: number;
};
type Result = {
  notes: Note[]; has_more: boolean; content_bytes: number; guidance: string; recurring_terms: string[];
  related: { project_id: string; name: string; citations: string[] }[];
};
type Report = { enabled: boolean; issues: string[]; shared: boolean; written: number; pending: number; conflict: number; error: number };

export function Memory({state}: { state: Snapshot }) {
  return <Library key={state.project.id} state={state}/>;
}

function Library({state}: { state: Snapshot }) {
  const pid = state.project.id;
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [scope, setScope] = useState("current");
  const [history, setHistory] = useState(false);
  const [offset,setOffset] = useState(0);
  const [tick, setTick] = useState(0);
  const [data, setData] = useState<Result>();
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [detail, setDetail] = useState<Note>();
  const [citations, setCitations] = useState<Record<string,string>>({});
  const [editor, setEditor] = useState<"note"|"retro">();
  const [revision, setRevision] = useState<Note>();
  const cited = Object.keys(citations);
  const admin = state.actor.role === "admin";
  const refresh = () => setTick(i => i+1);

  useEffect(() => setOffset(0),[query,category,scope,history]);
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setLoading(true);
    setData(undefined);
    const timer = window.setTimeout(() => {
      void Promise.all([
        api<Result>(url("/api/memory/search",pid), "POST", {query,category:category||null,scope,history,offset}, signal),
        api<Report>(url("/api/memory/status", pid), "GET", undefined, signal)
      ]).then(([result, status]) => {
        if (!signal.aborted) {
          setData(result);
          setReport(status);
          setError("");
        }
      }).catch(err => { if (!signal.aborted) setError(String(err)); })
        .finally(() => { if (!signal.aborted) setLoading(false); });
    }, 280);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [tick, query, category, scope, history, pid, offset]);

  useEffect(() => {
    if (!report?.enabled || !report.pending || loading) return;
    const timer = window.setTimeout(() => {
      void api<Report>(url("/api/memory/status", pid)).then(setReport).catch(err => setError(String(err)));
    }, 6500);
    return () => window.clearTimeout(timer);
  }, [report, loading, pid]);

  async function act(fn: () => Promise<void>) {
    setBusy(true); setError(""); setNotice("");
    try { await fn(); }
    catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }
  function close() {
    if (busy) return;
    setEditor(undefined); setRevision(undefined); setDetail(undefined); setError("");
  }
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const body = editor === "retro"
      ? {answers:fields.getAll("answer"), evidence:cited}
      : {title:fields.get("title"), category:fields.get("category"), task_id:fields.get("task_id") || null,
         observations:fields.get("observations"), suggestion:fields.get("suggestion"), replaces:revision?.id};
    void act(async () => {
      const result = await api<{id:string}>(url("/api/memory",pid), "POST", body, undefined, undefined, state.actor.id);
      if (editor === "retro") setCitations({});
      setNotice("Saved in this project as " + result.id + ". Markdown export is queued.");
      setEditor(undefined); setRevision(undefined); setOffset(0); setQuery(""); setScope("current"); setCategory(""); refresh();
    });
  }
  function cite(note: Note) {
    setCitations(current => {
      const next = {...current};
      if (next[note.id]) delete next[note.id];
      else next[note.id] = note.title;
      return next;
    });
  }
  return <>
    <div className="section-toolbar">
      <div className="button-row">
        <button className="button button-primary" disabled={busy} onClick={() => {setError("");setEditor("note");}}>Add lesson</button>
        <button className="button" disabled={busy || !cited.length} onClick={() => {setError("");setEditor("retro");}}>Write retrospective ({cited.length}/8)</button>
        <button className="button" disabled={busy || loading} onClick={refresh}>Refresh</button>
      </div>
      <span className="muted">Select project evidence to start a retrospective.</span>
    </div>
    {error && !editor && !detail && <Notice tone="error" message={error}/>}
    {notice && <Notice tone="success" message={notice}/>}
    <section className="panel" aria-label="Project knowledge">
      <div className="panel-header">
        <label>Search records<input type="search" placeholder="Subject or project" maxLength={180} value={query} onChange={e => setQuery(e.target.value)}/></label>
        <label>Collection<select value={scope} onChange={e => setScope(e.target.value)}>
          <option value="current">This project</option><option value="previous">Other shared projects</option>
          <option value="all">All accessible notes</option><option value="brief">Pre-hackathon briefing</option>
        </select></label>
        <label>Topic<select value={category} onChange={e => setCategory(e.target.value)}>
          <option value="">All topics</option>{categories.map(c => <option key={c} value={c}>{readable(c)}</option>)}
        </select></label>
        <label className="check"><input type="checkbox" checked={history} onChange={e=>setHistory(e.target.checked)}/>Include older versions</label>
      </div>
      {scope === "brief" && <div className="dialog-body">
        <h2>Pre-Hackathon Intelligence Briefing</h2>
        <p>Matches use your search terms or this project’s brief. Check compatibility and competition rules before reuse.</p>
        {!!data?.related.length && <p>Related projects · {data.related.map(r=>r.name).join(", ")}</p>}
        {!!data?.recurring_terms.length && <p>Recurring terms to investigate · {data.recurring_terms.join(", ")}</p>}
      </div>}
      {loading ? <p role="status" className="empty">Searching project records…</p> :
        data && !data.notes.length ? <Empty>No matching records. Check the topic or ask an administrator to share a previous project.</Empty> :
        data?.notes.map(note => <article key={note.id} className="panel-header">
          <div style={{minWidth:0,flex:"1 1 26rem"}}>
            <small className="muted">{note.project_name} · {readable(note.category)} · v{note.version} · <Stamp value={note.at}/></small>
            <h3>{note.title}</h3>
            <p className="preserve">{note.body}</p>
            <code className="muted">{note.source}</code>
          </div>
          <div className="button-row">
            {note.project_id===pid && <label className="check"><input type="checkbox" checked={!!citations[note.id]} disabled={!citations[note.id] && cited.length>=8} onChange={()=>cite(note)}/>Cite</label>}
            <button className="button" disabled={busy} onClick={()=>void act(async()=>setDetail(await api<Note>(url("/api/memory/notes/"+note.id,pid))))}>Read note</button>
          </div>
        </article>)}
      {data && (offset>0 || data.has_more) && <div className="panel-header">
        <button className="button" disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-12))}>Previous</button>
        <span>Page {1+offset/12}</span>
        <button className="button" disabled={!data.has_more} onClick={()=>setOffset(offset+12)}>Next</button>
      </div>}
      {data && <p className="dialog-body muted">{data.guidance} Showing up to 12 matches · {data.content_bytes.toLocaleString()} bytes of titles and excerpts.</p>}
    </section>
    {report && <section className="panel">
      <div className="panel-header"><h2>Obsidian export</h2>
        <span>{report.written} written · {report.pending} pending · {report.conflict} conflicts · {report.error} errors</span>
        {admin && report.enabled && <button className="button" disabled={busy} onClick={()=>void act(async()=>{
          const result = await api<Record<string,number>>(url("/api/memory/export",pid),"POST",{});
          if (result.conflict || result.error) { refresh(); setNotice(""); }
          else { setNotice("Export checked against the project database."); refresh(); }
        })}>Verify and export</button>}
      </div>
      <div className="dialog-body">
        {!report.enabled && <Notice message="Markdown export is disabled on this host. Knowledge records remain in the Hub database."/>}
        {report.issues.map(path=><p key={path}><code>{path}</code></p>)}
        {!!(report.error || report.conflict) && <Notice tone="error" message="Check vault permissions and move conflicting edited files to HumanNotes before retrying. Existing files are preserved."/>}
        <p>Cross-project access is {report.shared ? "enabled" : "off"}. Sharing allows members present in both projects to retrieve all current and future generated records, including older versions.</p>
        {admin && <button className="button" disabled={busy} onClick={()=>void act(async()=>{
          const result = await api<{shared:boolean}>(url("/api/memory/share",pid),"POST",{enabled:!report.shared}, undefined, undefined, state.actor.id);
          setReport({...report,shared:result.shared}); refresh();
        })}>{report.shared ? "Stop sharing across projects" : "Share project memory"}</button>}
      </div>
    </section>}
    {detail && <Modal title={detail.title} onClose={close} closeDisabled={busy}><div className="dialog-body">
      {error && <Notice tone="error" message={error}/>}
      <p>{detail.project_name} · {detail.author} · <Stamp value={detail.at}/></p>
      <p className="preserve">{detail.body}</p>
      <p>Source · <code>{detail.source}</code></p>
      <p>Revision · <code>{detail.revision || "No Git revision recorded"}</code></p>
      <p>Record · <code>{detail.id}</code> · v{detail.version}</p>
      {detail.author===state.actor.id && detail.project_id===pid && topics.includes(detail.category) && detail.id===detail.latest_id &&
        <button className="button" onClick={()=>{setRevision(detail);setDetail(undefined);setEditor("note");}}>Revise record</button>}
      {detail.author===state.actor.id && detail.project_id===pid && topics.includes(detail.category) && detail.id!==detail.latest_id &&
        <button className="button" disabled={busy} onClick={()=>void act(async()=>{
          await api(url("/api/memory/restore/"+detail.id,pid)+"&latest_id="+encodeURIComponent(detail.latest_id),"POST",{}, undefined, undefined, state.actor.id);
          setDetail(undefined); setOffset(0); setHistory(false); setNotice("Restored as a new version."); refresh();
        })}>Restore as a new version</button>}
    </div></Modal>}
    {editor && <Modal title={editor==="retro"?"Project retrospective":revision?"Revise record":"Add lesson"} onClose={close} closeDisabled={busy}>
      <form className="dialog-body" onSubmit={save}>
        <fieldset className="form-fields" disabled={busy}>
          {editor==="retro" ? <>
            <p>Evidence from {state.project.name}</p>
            {cited.map(id=><small key={id}>{citations[id]} · {id}</small>)}
            {questions.map(q=><label key={q}>{q}<textarea name="answer" required maxLength={450}/></label>)}
          </> : <>
            <label>Topic<select name="category" defaultValue={revision?.category}>{(revision?[revision.category]:topics).map(t=><option key={t} value={t}>{readable(t)}</option>)}</select></label>
            <label>Title<input name="title" defaultValue={revision?.title} required maxLength={180}/></label>
            <label>Evidence or observed outcome<textarea name="observations" defaultValue={revision?.body.split("\n")[0].replace("Reported observations — ","")} required maxLength={450}/></label>
            <label>Suggestion for next time<input name="suggestion" maxLength={180} defaultValue={revision?.body.split("\n")[1]?.replace("Suggestion — ","")}/></label>
            <label>Source<select name="task_id" defaultValue={revision?.source.match(/^task\/(\S+)/)?.[1]}><option value="">Project</option>{state.tasks.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label>
          </>}
          <p className="muted">Keep credentials out of notes. Each save creates a permanent version.</p>
          {error && <Notice tone="error" message={error}/>}
          <button className="button button-primary" type="submit">{busy?"Saving…":"Save record"}</button>
        </fieldset>
      </form>
    </Modal>}
  </>;
}
