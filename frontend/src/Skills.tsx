import { useEffect, useState } from "react";
import { api, time, url, type Snapshot } from "./api";
import { Notice } from "./common";

type Tool = {name:string; source:string; revision:string; version:string; target:string;
  dependencies:string; action:string; conflicts:string; uninstall:string};
type Report = {tool:string; installed:string; active:string; configured:string; at:string; revision:string};
type Excerpt = {id:string; repository:string; branch:string; commit:string; dirty:boolean; fingerprint:string;
  indexed_at:string; graphify:string; count:number; total_matches:number; freshness:string};
type Registry = {skills:Tool[]; reports:Report[]; graphs:Excerpt[]; caveman:boolean};

export function Skills({state}:{state:Snapshot}) {
  return <ProjectSkills key={state.project.id+"-"+state.actor.id} state={state}/>;
}

function ProjectSkills({state}:{state:Snapshot}) {
  const [registry, setRegistry] = useState<Registry>();
  const [pending,setPending] = useState(false);
  const [error,setError] = useState("");
  const [message,setMessage] = useState("");
  const [graphNotice,setGraphNotice] = useState(false);
  const [reload,setReload] = useState(0);
  const project=state.project.id;
  const actor=state.actor.agent_id;
  useEffect(()=>{
    const request=new AbortController();
    setError(""); setRegistry(undefined); setMessage("");
    void api<Registry>(url("/api/skills",project),"GET",undefined,request.signal)
      .then(data=>{ if(!request.signal.aborted) setRegistry(data); })
      .catch(e=>{ if(!request.signal.aborted) setError(e.message); });
    return ()=>request.abort();
  },[project,actor,reload]);

  async function save(path:string,body?:object) {
    setGraphNotice(path==="graph"); setError(""); setMessage(""); setPending(true);
    try {
      let payload=body;
      if(body instanceof File){
        if(body.size>225000) throw new Error("Export a smaller graph excerpt.");
        payload=JSON.parse(await body.text());
      }
      const result=await api<Registry>(url("/api/skills/"+path,project),body?"PUT":"DELETE",payload,undefined,undefined,state.actor.id);
      setRegistry(result); setMessage(body?"Saved in this project.":"Your excerpt was removed.");
    } catch(e) {
      setError(e instanceof Error?e.message:"Unable to save.");
    } finally { setPending(false); }
  }

  return <>
    <section className="panel" aria-labelledby="registry-title">
      <header className="panel-header">
        <h2 id="registry-title">Skill registry</h2>
        <button className="button" disabled={pending} onClick={()=>setReload(r=>r+1)}>Refresh registry</button>
      </header>
      {error && (!registry || !graphNotice) && <Notice tone="error" message={error}/>}
      {message && !graphNotice && <Notice tone="success" message={message}/>}
      {!registry && !error && <p role="status">Loading skills…</p>}
      {registry && <div className="saver-job">
        <p>Record what you checked on your own device. These reports describe the last observation. They never change a native session.</p>
        {registry.skills.map(skill=>{
          const report=registry.reports.find(r=>r.tool===skill.name && r.revision===skill.revision);
          const pony=skill.name==="Ponytail";
          return <details key={skill.name} className="saver-job">
            <summary><strong>{skill.name}</strong> · {skill.version} · {report?.installed??"unverified"}
              {report && <> · observed {report.active} · {time(report.at)}</>}</summary>
            <p>{skill.action}</p>
            <dl className="saver-topline">
              <div><dt>Target</dt><dd>{skill.target}</dd></div>
              <div><dt>Dependencies</dt><dd>{skill.dependencies}</dd></div>
              <div><dt>Source revision</dt><dd><a href={skill.source} rel="noreferrer" target="_blank">{skill.revision.slice(0,10)}</a></dd></div>
            </dl>
            <p>Conflicts · {skill.conflicts}</p><p>Removal · {skill.uninstall}</p>
            {pony && <p>Installed mode · {report?.configured??"unverified"}. Set your requested mode in <a href="#saver">Saver</a>.</p>}
            {skill.name==="Caveman" && <button type="button" className="button" disabled={pending}
              onClick={()=>void save("concise",{enabled:!registry.caveman})}>{registry.caveman?"Disable":"Enable"} concise status guidance</button>}
            <form key={report?.at??"empty"} className="saver-preference" onSubmit={e=>{
              e.preventDefault();
              const values=new FormData(e.currentTarget);
              const installed=values.get("installed");
              void save("report",{tool:skill.name,installed,
                active:installed==="installed"?values.get("active"):"unverified",
                configured:installed==="installed" && pony?values.get("configured"):"unverified"});
            }}>
              <label>Pinned revision<select name="installed" defaultValue={report?.installed??"unverified"}>
                <option value="unverified">Unverified</option><option value="absent">Absent</option><option value="installed">Installed</option>
              </select></label>
              {pony && <label>Installed mode<select name="configured" defaultValue={report?.configured??"unverified"}>
                {["unverified","off","lite","full","ultra"].map(mode=><option key={mode}>{mode}</option>)}
              </select></label>}
              <label>Observed in session<select name="active" defaultValue={report?.active??"unverified"}>
                {(pony?["unverified","off","lite","full","ultra"]:["unverified","off","active"]).map(mode=><option key={mode}>{mode}</option>)}
              </select></label>
              <button className="button" disabled={pending}>Record observation</button>
            </form>
          </details>;
        })}
      </div>}
    </section>
    {registry && <section className="panel">
      <header className="panel-header"><h2>Graphify excerpts</h2></header>
      <div className="saver-job">
        <p>Run <code>scripts/graph_index.py</code> locally with <code>--project {project}</code>. Inspect the exported paths and symbols before sharing with this team. Each upload replaces your previous excerpt.</p>
        <form className="form-fields" onSubmit={e=>{
          e.preventDefault();
          const file=new FormData(e.currentTarget).get("file");
          if(file instanceof File) void save("graph",file);
        }}>
          <label>Reviewed JSON excerpt<input type="file" name="file" accept=".json" required/></label>
          <button className="button" disabled={pending}>{pending?"Saving…":"Share with project"}</button>
        </form>
        {graphNotice && error && <Notice tone="error" message={error}/>}
        {graphNotice && message && <Notice tone="success" message={message}/>}
        {!registry.graphs.length && <p>No excerpts shared yet.</p>}
        {registry.graphs.map(g=><details key={g.id}>
          <summary>{g.repository} · {g.branch} · {g.commit.slice(0,10)} · {g.freshness}</summary>
          <p>{g.id} shared {g.count} of {g.total_matches} matches from Graphify {g.graphify}, indexed {time(g.indexed_at)}.</p>
          <p>{g.dirty?"Dirty":"Clean"} tree · <code>{g.fingerprint}</code></p>
          <p>Use <code>graph_query</code> in MCP. Missing edges cannot rule out dependencies.</p>
          {g.id===actor && <button type="button" className="button" disabled={pending} onClick={()=>void save("graph")}>Remove my excerpt</button>}
        </details>)}
      </div>
    </section>}
  </>;
}
