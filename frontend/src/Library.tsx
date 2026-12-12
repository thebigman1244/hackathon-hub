import { useEffect, useState } from "react";
import { api, url, type Snapshot } from "./api";
import { Notice } from "./common";
import "./library.css";

type Entry = { id:string; title:string; when:string; category:string; revision:string; bytes:number; matched:string[] };
type Results = { total:number; version:string; next_offset:number|null; items:Entry[]; categories:Record<string,number> };
type Guide = Entry & { steps:string[]; checks:string[]; avoid:string[]; dependencies:string[]; safety:string; source:string; verification:string; license:string; clients:string[] };

function Detail({entry,state}:{entry:Entry;state:Snapshot}) {
  const [card,show] = useState<Guide>();
  const [notice,notify] = useState("");
  const [retry,again] = useState(0);
  const path=url("/api/library/"+entry.id,state.project.id)+"&revision="+entry.revision;
  useEffect(()=>{
    const c=new AbortController();
    api<Guide>(path,"GET",undefined,c.signal,undefined,state.actor.id)
      .then(result=>{if(!c.signal.aborted)show(result)})
      .catch(e=>{if(!c.signal.aborted)notify(e.message)});
    return ()=>c.abort();
  },[path,state.actor.id,retry]);
  const prompt='Load skill_load(skill_id="'+entry.id+'", revision="'+entry.revision+'") for this task. Verify prerequisites before applying any guidance.';
  if(!card) return notice ? <div><Notice tone="error" message={notice}/><button className="button" onClick={()=>{notify("");again(n=>n+1)}}>Retry</button></div> : <p role="status">Reading guide…</p>;
  return <div className="guide-body">
    <p><strong>Requires </strong>{card.dependencies.join(" · ") || "No additional tools"}</p>
    <h4>Workflow</h4><ol>{card.steps.map(s=><li key={s}>{s}</li>)}</ol>
    <h4>Verify</h4><ul>{card.checks.map(s=><li key={s}>{s}</li>)}</ul>
    {card.avoid.length>0 && <><h4>Avoid</h4><ul>{card.avoid.map(s=><li key={s}>{s}</li>)}</ul></>}
    <p className="muted">{card.safety}</p>
    <div className="button-row">
      <button className="button button-small" onClick={async()=>{try{await navigator.clipboard.writeText(prompt);notify("Copied prompt for your paired client.")} catch {notify(prompt)}}}>Copy MCP prompt</button>
      <a href={path+"&download=true"} download>Download skill ZIP</a>
    </div>
    {notice && <p role="status">{notice}</p>}
    <details><summary>Origin, compatibility and setup</summary>
      <p>{card.source} · {card.clients.join(" / ")} · {card.verification}</p><p>{card.license}</p>
      <p>Use the MCP prompt for one task. For an optional local copy, inspect SKILL.md first. Check for an existing equivalent in your project. Extract just this folder under <code>.agents/skills/</code> for Codex or <code>.claude/skills/</code> for Claude Code. Restart and check discovery. Remove only your added folder to roll back.</p>
      <small>SKILL.md SHA-256 <code>{entry.revision}</code></small>
    </details>
  </div>;
}

export function Library({state}:{state:Snapshot}) {
  const [query,setQuery]=useState("");
  const [category,setCategory]=useState("");
  const [task,setTask]=useState("");
  const [offset,page]=useState(0);
  const [open,expand]=useState("");
  const [index,update]=useState<Results>();
  const [error,fail]=useState("");
  const [pending,wait]=useState(true);
  const [retry,again]=useState(0);
  const revision=state.tasks.find(t=>t.id===task)?.revision;
  const path=url("/api/library",state.project.id);
  function reset(){page(0);expand("");}
  useEffect(()=>{
    const c=new AbortController();
    wait(true);fail("");
    const params=new URLSearchParams({query,offset:String(offset)});
    if(category)params.set("category",category);
    if(task)params.set("task_id",task);
    const timer=setTimeout(()=>{
      api<Results>(path+"&"+params,"GET",undefined,c.signal,undefined,state.actor.id)
        .then(r=>{if(!c.signal.aborted)update(r)})
        .catch(e=>{if(!c.signal.aborted)fail(e.message)})
        .finally(()=>{if(!c.signal.aborted)wait(false)});
    },180);
    return ()=>{clearTimeout(timer);c.abort()};
  },[path,state.actor.id,query,offset,category,task,revision,retry]);
  const count=Object.values(index?.categories??{}).reduce((a,b)=>a+b,0);
  return <section className="panel guide-index" aria-label="Skill library">
    <header className="panel-header"><h2>Skill library</h2><span className="muted">{index && count+" guides · v"+index.version}</span></header>
    <div className="guide-filters">
      <label>Search skills<input type="search" value={query} maxLength={240} placeholder="FastAPI, Go, pitch…" onChange={e=>{setQuery(e.target.value);reset()}}/></label>
      <label>Match a task<select value={task} onChange={e=>{setTask(e.target.value);reset()}}><option value="">Browse all</option>
        {state.tasks.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label>
      <label>Category<select value={category} onChange={e=>{setCategory(e.target.value);reset()}}><option value="">All categories</option>
        {Object.entries(index?.categories??{}).sort().map(([k,n])=><option key={k} value={k}>{k} ({n})</option>)}</select></label>
    </div>
    <p className="panel-note">Matching uses task text and paths locally on the Hub. Open one guide to read it. Sizes measure the exported instructions in bytes. No paid request or installation runs here.</p>
    {error ? <div className="guide-body"><Notice tone="error" message={error}/><button className="button" onClick={()=>again(n=>n+1)}>Retry</button></div> :
      pending ? <p className="panel-note" role="status">Finding guides…</p> : index && <>
      {!index.items.length && <p className="panel-note">No matches. <button className="text-button" onClick={()=>{reset();setCategory("");setTask("");setQuery("")}}>Browse the library</button></p>}
      {index.items.map(item=><article key={item.id}>
        <button className="guide-row" aria-expanded={open===item.id} onClick={()=>expand(open===item.id?"":item.id)}>
          <span className="muted">{item.category}</span>
          <span><strong>{item.title}</strong><small>{item.when}</small>{item.matched.length>0 && <small>Matched {item.matched.join(", ")}</small>}</span>
          <small>{item.bytes.toLocaleString()} B {open===item.id?"−":"+"}</small>
        </button>
        {open===item.id && <Detail key={item.revision} state={state} entry={item}/>}
      </article>)}
      <footer className="panel-header"><small role="status">{index.items.length ? (offset+1)+"–"+(offset+index.items.length)+" of "+index.total : "0 matches"}</small>
        <div className="button-row">
          <button className="button button-small" disabled={!offset} onClick={()=>{page(Math.max(0,offset-6));expand("")}}>Previous</button>
          <button className="button button-small" disabled={index.next_offset===null} onClick={()=>{page(index.next_offset??0);expand("")}}>Next</button>
        </div>
      </footer>
    </>}
  </section>;
}
