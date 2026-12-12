import { useEffect, useRef, useState } from "react";
import { api, person, time, url, type Snapshot } from "./api";
import { Empty, Notice, Stamp } from "./common";

type Kind = "task" | "message" | "review";
type Link = { kind: Kind; target_id: string };
type Draft = { id: string; filename: string; size: number; received: number; expires_at: string };
type Artifact = Omit<Draft, "expires_at"> & {
  owner: string; uploader: string; readers: string[]; links: Link[]; created_at: string;
  version: number; sha256: string; mime_type: string;
};
type Page = { files: Artifact[]; drafts: Draft[]; used: number; quota: number; count: number; max_files: number; next_offset: number | null };
type Review = { id: string; task_id: string; revision: string };
const size = (n: number) => n >= 1048576 ? (n / 1048576).toFixed(2) + " MiB" : n.toLocaleString() + " B";
const message = (error: unknown) => error instanceof Error ? error.message : "Unable to complete file operation.";
const key = (l: Link) => l.kind + "/" + l.target_id;

export function FileLink({ project, kind, id, onOpen }: { project: string; kind: Kind; id: string; onOpen?: () => void }) {
  return <a href={"#files?" + new URLSearchParams({ project, kind, id })} onClick={onOpen}>Attachments</a>;
}

function selected(project: string) {
  const params = new URLSearchParams(location.hash.split("?")[1]);
  return params.get("project") === project ? params.get("kind") + "/" + params.get("id") : "";
}

async function digest(file: Blob) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer()));
  return Array.from(hash, byte => byte.toString(16).padStart(2, "0")).join("");
}

async function download(project: string, actor: string, file: Artifact) {
  const response = await fetch(url("/api/files/" + file.id + "/download", project), {headers: {"X-Hub-Actor": actor}});
  if (!response.ok) throw new Error("Download unavailable. Check your access and refresh the file list.");
  const content = await response.blob();
  if (content.size !== file.size || await digest(content) !== file.sha256)
    throw new Error("The file failed integrity verification. Download stopped.");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(content);
  link.download = file.filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  return "Integrity verified. Check your browser downloads for " + file.filename + ".";
}

async function upload(project: string, actor: string, file: File, progress: (n: number) => void) {
  if (file.size > 8388608) throw new Error("Choose a file up to 8 MiB.");
  const sha256 = await digest(file);
  let upload_id: string | undefined;
  let offset = 0;
  do {
    const bytes = new Uint8Array(await file.slice(offset, offset + 65536).arrayBuffer());
    let binary = "";
    for (const b of bytes) binary += String.fromCharCode(b);
    const part: Artifact | {upload_id: string; offset: number} = await api(url("/api/files", project), "POST", {
      filename: file.name, mime_type: file.type || "application/octet-stream", size: file.size,
      offset, data_base64: btoa(binary), upload_id, sha256,
    }, undefined, undefined, actor);
    if ("id" in part) {
      if (part.sha256 !== sha256) throw new Error("Stored digest differs. Check the artifact before sharing.");
      return part;
    }
    upload_id = part.upload_id;
    offset = part.offset;
    progress(offset);
  } while (offset < file.size);
  throw new Error("Finalization was not confirmed. Refresh to check the upload.");
}

export function Files({ state }: { state: Snapshot }) {
  const project = state.project.id;
  const input = useRef<HTMLInputElement>(null);
  const [target, setTarget] = useState(() => selected(project));
  const [filter, setFilter] = useState(Boolean(target));
  const [page, setPage] = useState<Page>();
  const [reviews, setReviews] = useState<Review[]>([]);
  const [reviewError, setReviewError] = useState("");
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [stale, setStale] = useState("");
  const [notice, setNotice] = useState("");
  const [kind, target_id] = target.split("/");
  const linked = filter && target;
  const path = url("/api/files", project) + "&offset=" + offset + (linked ? "&" + new URLSearchParams({ kind, target_id }) : "");
  const fileEvent = state.events.find(e => e.kind.startsWith("file."))?.id;
  const reviewEvent = state.events.find(e => e.kind.startsWith("review."))?.id;
  const refresh = () => setReload(x => x + 1);
  const name = (id: string) => person(state.agents, id, state.actor);
  useEffect(() => {
    const sync = () => { setTarget(selected(project)); setFilter(!!selected(project)); setOffset(0); };
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, [project]);
  useEffect(() => {
    const abort = new AbortController();
    void api<Page>(path, "GET", undefined, abort.signal, undefined, state.actor.id).then(p => {
      if (!abort.signal.aborted) { setPage(p); setStale(""); }
    }).catch(err => { if (!abort.signal.aborted) setStale(message(err)); });
    return () => abort.abort();
  }, [path, reload, fileEvent]);
  useEffect(() => {
    const abort = new AbortController();
    void api<Review[]>(url("/api/reviews", project), "GET", undefined, abort.signal)
      .then(data => { if (!abort.signal.aborted) { setReviews(data); setReviewError(""); } })
      .catch(err => { if (!abort.signal.aborted) setReviewError(message(err)); });
    return () => abort.abort();
  }, [project, reviewEvent, reload]);
  const targets = new Map<string,string>();
  for (const t of state.tasks) targets.set("task/" + t.id, "Task · " + t.title);
  for (const m of state.messages) targets.set("message/" + m.id, "Message · " + name(m.sender) + " · " + m.body.slice(0, 60));
  for (const r of reviews) targets.set("review/" + r.id, "Review · " + (targets.get("task/" + r.task_id) || r.task_id) + " · " + String(r.revision).slice(0, 10));

  async function perform(action: () => Promise<string>, pending = "Saving…") {
    setBusy(pending); setNotice(""); setError("");
    try { setNotice(await action()); }
    catch (err) { setError(message(err)); }
    finally { setBusy(""); refresh(); }
  }
  function change(id: string, suffix: string, result: string, body?: object) {
    void perform(async () => {
      await api(url("/api/files/" + id + suffix, project), body ? "POST" : "DELETE", body, undefined, undefined, state.actor.id);
      return result;
    });
  }
  function remove(f: Draft | Artifact) {
    if (window.confirm("Delete " + f.filename + " for everyone with access to this version?")) change(f.id, "", "File removed.");
  }
  const canAttach = kind !== "message" || state.messages.some(m => m.id === target_id && [state.actor.id, state.actor.agent_id].includes(m.sender));
  return <fieldset className="stack" disabled={!!busy} aria-busy={!!busy}>
    <form className="form-fields" onSubmit={e => {
      e.preventDefault();
      const file = input.current?.files?.[0];
      if (!file) return;
      void perform(async () => {
        setBusy("Checking file…");
        const saved = await upload(project, state.actor.id, file, n => setBusy("Uploaded " + size(n) + " of " + size(file.size)));
        if (input.current) input.current.value = "";
        setFilter(false); setOffset(0);
        return saved.filename + " v" + saved.version + " stored privately. Expand it to share or attach.";
      });
    }}>
      <label>Upload an artifact up to 8 MiB<input required type="file" ref={input}/></label>
      <div className="button-row"><button className="button button-primary">Upload privately</button>
        <small className="muted">A matching filename creates a separate version. Keep credentials out of files.</small>
      </div>
    </form>
    {busy && <p role="status">{busy}</p>}
    {error && <Notice tone="error" message={error}/>}
    {notice && <Notice tone="success" message={notice}/>}
    {stale && <Notice tone="error" message={"File list may be outdated. " + stale}/>}
    {reviewError && <Notice tone="error" message={"Review targets unavailable. " + reviewError}/>}
    <div className="form-grid">
      <label>Attachment target<select value={target} onChange={e => { setTarget(e.target.value); setOffset(0); if (!e.target.value) setFilter(false); }}>
        <option value="">Choose a task, message or review</option>
        {target && !targets.has(target) && <option value={target}>{target}</option>}
        {Array.from(targets, ([value, title]) => <option key={value} value={value}>{title}</option>)}
      </select></label>
      <div className="button-row">
        <label><input type="checkbox" disabled={!target} checked={filter} onChange={e => { setFilter(e.target.checked); setOffset(0); }}/> Only attached files</label>
        <button type="button" className="button button-small" onClick={refresh}>Refresh</button>
      </div>
    </div>
    {!canAttach && <Notice message="Only the sender can attach files to a message."/>}
    {!page && !stale && <p role="status">Loading artifacts…</p>}
    {page && <section className="panel">
      <header className="panel-header"><h2>Project storage</h2><small>{size(page.used)} of {size(page.quota)} · {page.count} of {page.max_files} files</small></header>
      <p className="panel-note">Storage includes private files and pending uploads. Attaching a file keeps its permissions. Grant access separately.</p>
      {page.drafts.map(d => <div className="panel-header" key={d.id}>
        <span>{d.filename} · Incomplete · {size(d.received)} of {size(d.size)} · Expires {time(d.expires_at)}</span>
        <button className="button button-small" onClick={() => remove(d)}>Discard</button>
      </div>)}
      {!page.files.length && <Empty>{linked ? "No visible attachments. Clear the filter to select a version to attach." : "No visible files on this page."}</Empty>}
      <ul className="record-list">{page.files.map(f => {
        const own = f.owner === state.actor.agent_id;
        return <li key={f.id} className="message-row"><details>
          <summary>{f.filename} · v{f.version} · {size(f.size)} · {name(f.owner)} · {f.readers.length ? "Shared" : "Private"}</summary>
          <div className="id-line"><code>{f.id}</code><Stamp value={f.created_at}/></div>
          <p>{f.mime_type} · Uploaded by {f.uploader}</p>
          <p>SHA-256 <code>{f.sha256}</code></p>
          <div className="button-row">
            <button className="button button-small" onClick={() => void perform(() => download(project, state.actor.id, f), "Downloading and checking SHA-256…")}>Download</button>
            {own && <button className="button button-small" onClick={() => remove(f)}>Delete version</button>}
          </div>
          <div className="button-row"><strong>Read access</strong>
            {own ? state.agents.filter(a => a.id !== f.owner).map(a => {
              const allow = !f.readers.includes(a.id);
              return <button key={a.id} className="button button-small" onClick={() => change(f.id, "/share", "Access updated.", { agent_id: a.id, allow })}>
                {allow ? "Share with " : "Revoke from "}{a.name}
              </button>;
            }) : f.readers.map(name).join(", ")}
          </div>
          {f.links.map(link => <div key={key(link)} className="button-row">
            {targets.get(key(link)) || key(link)}
            {own && <button className="text-button" onClick={() => change(f.id, "/attach", "Attachment removed.", { ...link, attach: false })}>Unlink</button>}
          </div>)}
          {own && target && canAttach && !f.links.some(link => key(link) === target) &&
            <button className="button button-small" onClick={() => change(f.id, "/attach", "Version attached.", { kind, target_id })}>Attach to selected {kind}</button>}
        </details></li>;
      })}</ul>
      <div className="panel-header">
        <button disabled={!offset} className="button button-small" onClick={() => setOffset(Math.max(0, offset - 40))}>Previous</button>
        Page {1 + offset / 40}
        <button disabled={page.next_offset == null} className="button button-small" onClick={() => setOffset(page.next_offset ?? 0)}>Next</button>
      </div>
    </section>}
  </fieldset>;
}
