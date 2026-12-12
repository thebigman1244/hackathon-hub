import { useEffect, useState, type ReactNode } from "react";
import { api, person, type Snapshot, type Task, url } from "./api";
import { Stamp } from "./common";
import { hasRunnerConnection, McpStatus, useAgentClock } from "./AgentStatus";
import { Library } from "./Library";
import { Skills } from "./Skills";
import { Venice } from "./Venice";

export function useReading<T>(project: string, path: string | null, version?: number, expectedActor?: string) {
  const [value, setValue] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let pending = false;
    const load = async () => {
      if (pending || document.hidden || controller.signal.aborted) return;
      pending = true;
      try {
        const data = await api<T>(url(path, project), "GET", undefined, controller.signal, undefined, expectedActor);
        if (!controller.signal.aborted) {
          setValue(data);
          setError("");
        }
      } catch (issue) {
        if (controller.signal.aborted) return;
        setError(issue instanceof Error ? issue.message : "Unavailable");
      } finally {
        pending = false;
      }
    };
    void load();
    document.addEventListener("visibilitychange", load);
    const timer = setInterval(load, path === "/api/saver" ? 8000 : 30000);
    return () => {
      controller.abort();
      document.removeEventListener("visibilitychange", load);
      clearInterval(timer);
    };
  }, [path, project, version, retry, expectedActor]);
  return {
    value: error ? null : value,
    fallback: error
      ? <span className="warning-text">{error} <button className="text-button" onClick={() => { setRetry(n => n + 1); }}>Retry</button></span>
      : <span role="status">Checking…</span>
  };
}

type Review = {disposition: string; stale: boolean};
export function Priorities({ state, queue, open }: { state: Snapshot; queue: Task[]; open: (task: Task) => void }) {
  const revision = state.events.reduce((last, e) => /^(review|task)\./.test(e.kind) ? Math.max(last, e.id) : last, 0);
  const {value, fallback} = useReading<Review[]>(state.project.id, "/api/reviews", revision);
  const pending = value?.filter(review => review.disposition === "pending") || [];
  const stale = pending.filter(review => review.stale);
  const blocked = queue.filter(task => task.status === "blocked");
  const active = queue.filter(task => task.status === "in_progress");
  const unassigned = queue.filter(task => !task.owner);
  const waiting = state.messages.filter(item => !item.acknowledged_at && [state.actor.id, state.actor.agent_id].includes(item.recipient));
  const owner = person(state.agents, state.project.integration_owner);
  return <section className="priorities">
    <div className="objective">
      <h2>Project objective</h2>
      <p>{state.project.brief.trim() || "No brief recorded."}</p>
      <div className="tag-row"><a href="#project">Read project brief</a><span>Integration owner · {owner}</span></div>
    </div>
    <div className="handoffs">
      <h2>Next actions</h2>
      {blocked.length > 0 && <button className="text-button" onClick={() => open(blocked[0])}>
        <span className="warning-text">{blocked.length} blocked</span> · {blocked[0].title}
      </button>}
      {value ? <a href="#reviews">{pending.length} pending {pending.length === 1 ? "review" : "reviews"}
        {!!stale.length && <span className="warning-text"> · {stale.length} stale</span>}</a> : <div>Review queue · {fallback}</div>}
      {!!waiting.length && <a href="#messages">{waiting.length} awaiting acknowledgment</a>}
      <a href="#tasks">{active.length} in progress · {unassigned.length} unassigned · {queue.length} open</a>
    </div>
  </section>;
}

function veniceAccess(state: Snapshot) {
  return ["bryce-backend", "jayus-reviewer"].includes(state.actor.agent_id ?? "");
}

type Companion = { connected: boolean; paused: boolean; ready: boolean; last_contact: string; model?: string; provider_status?: string };
type Vault = {enabled: boolean; written: number; pending: number; conflict: number; error: number; shared: boolean};
type Provider = {available: boolean; configured: boolean; enabled: boolean; model: string; last_error?: string; checked_at?: string};

export function Tools({ state }: { state: Snapshot }) {
  const now = useAgentClock();
  const project = state.project.id;
  const saver = useReading<{enabled: boolean; companion: Companion | null}>(project, "/api/saver");
  const companion = saver.value?.companion;
  const vault = useReading<Vault>(project, "/api/memory/status");
  const provider = useReading<Provider>(project, veniceAccess(state) ? "/api/venice" : null, undefined, state.actor.id);
  const venice = provider.value;
  return <div className="stack">
    <Library key={state.project.id+state.actor.id} state={state}/>
    <section className="panel">
      <div className="panel-header"><h2>Provider and storage reports</h2><a href="#settings">Account settings</a></div>
      <dl className="evidence-facts tool-report">
        <div><dt>Hosted Jev</dt><dd>{saver.value ?
          <>{saver.value.enabled ? "Enabled" : "Disabled"} · {companion?.provider_status || "Provider unverified"} {companion?.model}</> : saver.fallback}
          {" "}<a href="#saver">Usage and controls</a></dd></div>
        <div><dt>Mac companion</dt><dd>{saver.value ? !companion ? "Unpaired" :
          <>{!companion.connected || now - Date.parse(companion.last_contact) > 24000 ? "No recent contact" : companion.paused ? "Paused" : companion.ready ? "Ready" : "Waiting for provider"} · <Stamp value={companion.last_contact}/></> : saver.fallback}</dd></div>
        <div><dt>Personal Venice</dt><dd>{!veniceAccess(state) ? "Unavailable for this role" : venice ?
          <>{!venice.available ? "Key storage unavailable" : !venice.configured ? "No key configured" : venice.enabled ? "Enabled" : "Disabled"}
          {venice.model && " · " + venice.model} · Last check <Stamp value={venice.checked_at}/>
          {venice.last_error && <p className="warning-text">{venice.last_error}</p>}</> : provider.fallback}</dd></div>
        <div><dt>Obsidian exports</dt><dd>{vault.value ?
          <>{!vault.value.enabled && <span className="warning-text">Markdown export disabled · </span>}{vault.value.written} written · {vault.value.pending} pending · {vault.value.conflict} conflicts · {vault.value.error} errors</> : vault.fallback}
          {" "}<a href="#memory">Explore memory</a></dd></div>
      </dl>
    </section>
    <section className="panel">
      <div className="panel-header"><h2>Client connections</h2><a href="#diagnostics">Inspect diagnostics</a></div>
      <dl className="evidence-facts tool-report">{state.agents.map(agent => <div key={agent.id}>
        <dt>{agent.name}</dt><dd className="tag-row"><McpStatus agent={agent} now={now}/>
          <span>{agent.mode !== "runner" ? "No managed runner" : hasRunnerConnection(agent, now) ? "Recent runner heartbeat" : "Runner contact missing or stale"}</span>
        </dd>
      </div>)}</dl>
    </section>
    <Skills state={state}/>
  </div>;
}

export function Settings({ state, team }: { state: Snapshot; team: ReactNode }) {
  return <div className="stack">
    <section className="panel">
      <div className="panel-header"><h2>Account access</h2><a href="#setup">Setup &amp; readiness</a><a href="#tools">Skills and connections</a></div>
      <dl className="evidence-facts tool-report">
        <div><dt>Signed in as</dt><dd>{state.actor.name} · {state.actor.role} · <code>{state.actor.agent_id || state.actor.id}</code></dd></div>
        <div><dt>Hub MCP endpoint</dt><dd><code>{state.mcp_url ?? "Public URL unavailable"}</code><p className="muted">Use the public Hub origin on other laptops. Pair each computer through Setup.</p></dd></div>
        <div><dt>Native access</dt><dd>Sign in directly through Codex or Claude Code. Keep native credentials on the participant’s device.</dd></div>
      </dl>
    </section>
    {veniceAccess(state) && <Venice state={state}/>}
    {team}
    <Hosting state={state}/>
  </div>;
}

type HostingReport = {
  macos: boolean; database_ready: boolean; checked_at: string;
  routes: {id: "cloudflare" | "zerotier" | "lan"; configured: boolean; current: boolean; last_request: string | null}[];
};
const accessNames = { cloudflare: "Cloudflare Tunnel", zerotier: "ZeroTier", lan: "Mango LAN" };

function Hosting({state}: {state: Snapshot}) {
  const now = useAgentClock();
  const host = useReading<HostingReport>(state.project.id, "/api/hosting", undefined, state.actor.id);
  const saver = useReading<{companion: Companion | null}>(state.project.id, "/api/saver");
  const companion = saver.value?.companion;
  const info = host.value;
  return <section className="panel">
    <div className="panel-header"><h2>MacBook hosting and recovery</h2><a href="#diagnostics">Hub diagnostics</a></div>
    <p className="panel-note">One Hub serves all four laptops. Request times show authenticated dashboard traffic since startup. They cannot confirm tunnel health or internet access.</p>
    <dl className="evidence-facts tool-report">
      <div><dt>Hub process</dt><dd>{info ? <>{info.macos ? "macOS" : "Other runtime"} · {info.database_ready ? "Database ready" : "Database unavailable"} · <Stamp value={info.checked_at}/></> : host.fallback}<p><code>{location.origin}</code></p></dd></div>
      <div><dt>Jev companion</dt><dd>{!saver.value ? saver.fallback : !companion ? "Unpaired" :
        <>{!companion.connected || now - Date.parse(companion.last_contact) > 24000 ? "Contact stale" : companion.paused ? "Paused" : companion.ready ? "Ready" : "Waiting for provider"} · <Stamp value={companion.last_contact}/></>}
        {" "}<a href="#saver">Controls</a></dd></div>
      {info?.routes.map(route => <div key={route.id}><dt>{accessNames[route.id]}</dt><dd>
        {!route.configured ? "No origin configured" : route.current ? "Current origin" : "Configured"}
        {route.last_request ? <> · Last request <Stamp value={route.last_request}/></> : route.configured && " · No requests observed"}
      </dd></div>)}
      <div><dt>Restart</dt><dd>Keep the Mac awake and connected to power. Use <code>scripts/mac_host.py</code> on the Mac for Hub status and restart. Restart the companion separately if needed.</dd></div>
      <div><dt>Backups</dt><dd>Use <code>scripts/recovery.py</code> to snapshot the database, shared files and vault. Verify the encrypted off-device copy using <code>docs/recovery.md</code>.</dd></div>
      <div><dt>Outage</dt><dd>Switch routes only if the Mac is running. Local coordination can continue on a trusted LAN without cloud inference. If the Mac fails, isolate it before restoring a verified backup on an authorized replacement.</dd></div>
    </dl>
  </section>;
}
