import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, label, latestRun, person, type Mutation, type Snapshot, url } from "./api";
import { Empty, Modal, Notice, Stamp, StateTag, Status } from "./common";
import { DispatchStatus, nativeName, useAgentClock, WorkStatus } from "./AgentStatus";
import { formatCost, formatCount, providerLabel } from "./saver-format";

type Preference = { agent_id: string; requested: string; installed_version: string | null;
  effective: string | null; source: string };
type Companion = {
  connected: boolean; last_contact: string; ready: boolean; paused: boolean;
  provider?: string | null; model: string | null; provider_status: string | null;
  limits: { daily_calls?: number; per_task_calls?: number; daily_budget_usd?: number; parallel_requests?: number };
};
type Source = { kind: string; id: string; revision: string | number };
type Result = {
  status: "ok" | "abstain" | "unavailable" | "error";
  reason?: string; model?: string; resolved_model?: string; provider?: string; answers?: Record<string, unknown>;
  usage?: { input_tokens: number; output_tokens: number; estimated_usd?: number; provider_reported_usd?: number };
  latency_ms?: number | null; cache_hit?: boolean; pricing_date?: string; error_code?: string;
};
type Job = {
  id: string; requester: string; task_id: string | null; status: string; created_at: string; deadline: string;
  model?: string | null; resolved_model?: string | null; provider?: string | null; result?: Result | null;
  source_refs?: Source[]; delivered_at?: string | null; attempt?: number;
  last_result_status?: string | null; last_error_code?: string | null;
  can_cancel?: boolean; can_retry?: boolean;
};
type SaverSnapshot = {
  enabled: boolean; companion: Companion | null; jobs: Job[];
  usage: { requests: number; reported_requests: number; input_tokens: number; output_tokens: number;
    estimated_usd: number | null; estimated_reports: number; provider_reported_usd: number;
    provider_charge_reports: number; cache_hits: number; abstentions: number; uncertain: number; retries: number };
  pony_tail: Preference[];
};
type JobControl = { job: Job; action: "cancel" | "retry" };

function companionState(companion: Companion | null) {
  if (!companion) return "Unpaired";
  if (!companion.connected) return "Offline";
  if (companion.paused) return "Paused";
  return companion.ready ? "Ready" : "Waiting for provider";
}

function displayStatus(value: string) {
  return value === "result_delivered" ? "Result fetched" : label(value);
}

function latency(value?: number | null) {
  return typeof value === "number" ? `${Math.round(value).toLocaleString()} ms` : "Unavailable";
}

function ResultDetails({ job }: { job: Job }) {
  const result = job.result;
  return <details className="saver-detail">
    <summary>Job details</summary>
    <dl className="evidence-facts">
      <div><dt>Job</dt><dd><code>{job.id}</code></dd></div>
      <div><dt>Submitted</dt><dd><Stamp value={job.created_at}/></dd></div>
      <div><dt>Deadline</dt><dd><Stamp value={job.deadline}/></dd></div>
      <div><dt>Fetched</dt><dd>{job.delivered_at ? <Stamp value={job.delivered_at}/> : "Awaiting fetch"}</dd></div>
      <div><dt>Provider</dt><dd>{providerLabel(result?.provider ?? job.provider)}</dd></div>
      <div><dt>Requested model</dt><dd>{job.model ? <code>{job.model}</code> : "Unavailable"}</dd></div>
      <div><dt>Resolved model</dt><dd>{result?.resolved_model || job.resolved_model || result?.model || "Unavailable"}</dd></div>
      <div><dt>Provider latency</dt><dd>{latency(result?.latency_ms)}</dd></div>
      {result?.cache_hit && <div><dt>Result source</dt><dd>Companion cache</dd></div>}
      {job.last_error_code && <div><dt>Failure</dt><dd>{label(job.last_error_code)}</dd></div>}
      {result?.usage && !result.cache_hit && <>
        <div><dt>Reported input</dt><dd>{formatCount(result.usage.input_tokens)} tokens</dd></div>
        <div><dt>Reported output</dt><dd>{formatCount(result.usage.output_tokens)} tokens</dd></div>
        <div><dt>Estimated charge</dt><dd>{formatCost(result.usage.estimated_usd)}{result.pricing_date ? ` (price dated ${result.pricing_date})` : ""}</dd></div>
        {typeof result.usage.provider_reported_usd === "number" && <div><dt>Provider charge</dt><dd>{formatCost(result.usage.provider_reported_usd)}</dd></div>}
      </>}
    </dl>
    {result?.reason && <p className="saver-reason preserve">{result.reason}</p>}
    {!!job.source_refs?.length && <div className="saver-sources">
      <h3>Source references</h3>
      <ul>{job.source_refs.map((source, i) => <li key={`${source.kind}-${source.id}-${i}`}>
        {label(source.kind)} <code>{source.id}</code> <span className="muted">Revision {source.revision}</span>
      </li>)}</ul>
    </div>}
    {result?.answers && Object.keys(result.answers).length > 0 && <pre className="saver-answers">{JSON.stringify(result.answers, null, 2)}</pre>}
  </details>;
}

export function Saver({ state, mutate, issue }: { state: Snapshot; mutate: Mutation; issue: () => void }) {
  const now = useAgentClock();
  const [data, setData] = useState<SaverSnapshot | null>(null);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [pending, setPending] = useState("");
  const [control, setControl] = useState<JobControl | null>(null);
  const activeRead = useRef<AbortController | null>(null);
  const project = state.project.id;
  const admin = state.actor.role === "admin";
  const load = useCallback(async () => {
    activeRead.current?.abort();
    const request = new AbortController();
    activeRead.current = request;
    try {
      const current = await api<SaverSnapshot>(url("/api/saver", project), "GET", undefined, request.signal);
      if (!request.signal.aborted) {
        setData(current);
        setLoadError("");
      }
    } catch (error) {
      if (!request.signal.aborted) setLoadError(error instanceof Error ? error.message : "Unable to read Saver status.");
    }
  }, [project]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 7000);
    return () => {
      clearInterval(timer);
      activeRead.current?.abort();
    };
  }, [load, state.cursor]);

  async function change(key: string, path: string, method: string, body?: object) {
    setPending(key);
    setActionError("");
    try {
      await mutate(path, method, body);
      setControl(null);
      await load();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Unable to apply the Saver change.");
    } finally {
      setPending("");
    }
  }

  function saveMode(event: FormEvent<HTMLFormElement>, agentId: string) {
    event.preventDefault();
    const mode = new FormData(event.currentTarget).get("mode");
    void change(agentId, "/api/saver", "PATCH", { agent_id: agentId, ponytail_mode: mode });
  }

  if (!data) return loadError ? <div className="error-retry">
    <Notice tone="error" message={loadError}/>
    <button className="button" onClick={() => void load()}>Retry status</button>
  </div> : <Empty>Loading Saver status…</Empty>;

  const { companion, jobs, usage, pony_tail: preferences } = data;
  const connection = companionState(companion);
  return <div className="stack">
    {loadError && <Notice tone="error" message={`Status could not refresh. ${loadError}`}/>}
    {actionError && !control && <Notice tone="error" message={actionError}/>}
    <section className="panel" aria-labelledby="saver-companion">
      <header className="panel-header">
        <div className="saver-heading"><h2 id="saver-companion">Shared companion</h2><Status tone={connection === "Ready" ? "good" : "neutral"}>{connection}</Status></div>
        {admin && <div className="button-row">
          <button className="button" onClick={issue}>Issue companion credential</button>
          <button className={`button${data.enabled ? "" : " button-primary"}`} disabled={Boolean(pending)}
            onClick={() => void change("enabled", "/api/saver", "PATCH", { enabled: !data.enabled })}>
            {pending === "enabled" ? "Saving…" : data.enabled ? "Disable Saver" : "Enable Saver"}
          </button>
        </div>}
      </header>
      <div className="saver-summary-body">
        <dl className="saver-topline">
          <div><dt>Saver</dt><dd>{data.enabled ? "Enabled" : "Disabled"}</dd></div>
          <div><dt>Provider</dt><dd>{providerLabel(companion?.provider)}</dd></div>
          <div><dt>Configured model</dt><dd>{companion?.model ? <code>{companion.model}</code> : "Unavailable"}</dd></div>
          <div><dt>Last contact</dt><dd><Stamp value={companion?.last_contact}/></dd></div>
        </dl>
        {companion?.connected && companion.provider_status && <p className="muted">{providerLabel(companion.provider)} reports {label(companion.provider_status).toLowerCase()}.</p>}
        {!companion && <p className="muted">Pair the companion from its local control page to process hosted decisions.</p>}
        {companion?.limits && Object.keys(companion.limits).length > 0 && <details className="saver-detail">
          <summary>Companion limits</summary>
          <dl className="saver-topline">
            <div><dt>Daily calls</dt><dd>{formatCount(companion.limits.daily_calls)}</dd></div>
            <div><dt>Calls per task</dt><dd>{formatCount(companion.limits.per_task_calls)}</dd></div>
            <div><dt>Daily cap</dt><dd>{formatCost(companion.limits.daily_budget_usd)}</dd></div>
            <div><dt>Parallel calls</dt><dd>{formatCount(companion.limits.parallel_requests)}</dd></div>
          </dl>
        </details>}
      </div>
    </section>
    <section className="panel" aria-labelledby="saver-usage">
      <header className="panel-header"><h2 id="saver-usage">Provider usage</h2></header>
      <div className="saver-summary-body">
        <dl className="saver-topline">
          <div><dt>Recorded requests</dt><dd>{formatCount(usage.requests)}</dd></div>
          <div><dt>Reported tokens</dt><dd>{usage.reported_requests ? `${formatCount(usage.input_tokens)} in, ${formatCount(usage.output_tokens)} out` : "Unavailable"}</dd></div>
          <div><dt>Estimated charge</dt><dd>{usage.estimated_reports ? formatCost(usage.estimated_usd) : "Unavailable"}</dd></div>
          <div><dt>Provider-reported charge</dt><dd>{usage.provider_charge_reports ? formatCost(usage.provider_reported_usd) : "Unavailable"}</dd></div>
          <div><dt>Cache hits</dt><dd>{formatCount(usage.cache_hits)}</dd></div>
          <div><dt>Abstentions</dt><dd>{formatCount(usage.abstentions)}</dd></div>
          <div><dt>Retries</dt><dd>{formatCount(usage.retries)}</dd></div>
          <div><dt>Uncertain attempts</dt><dd>{formatCount(usage.uncertain)}</dd></div>
        </dl>
        {usage.uncertain > 0 && <p className="warning-text">A provider may have billed an uncertain attempt. Review it before retrying.</p>}
      </div>
    </section>
    <section className="panel" aria-labelledby="saver-jobs">
      <header className="panel-header"><h2 id="saver-jobs">Decision jobs</h2></header>
      {jobs.length === 0 ? <Empty>No decision jobs for this project.</Empty> : <ul className="saver-list">
        {jobs.map((job) => {
          const title = state.tasks.find((task) => task.id === job.task_id)?.title;
          const owner = person(state.agents, job.requester, state.actor);
          const canAct = admin || state.actor.agent_id === job.requester;
          return <li key={job.id} className="saver-job">
            <div className="saver-job-heading">
              <div><h3>{title || (job.task_id ? job.task_id : "Project decision")}</h3><p className="muted">{owner}</p></div>
              <div className="tag-row"><Status tone={["uncertain", "expired", "cancelled"].includes(job.status) ? "warn" : "neutral"}>{displayStatus(job.status)}</Status>
                {job.last_result_status && <StateTag state={job.last_result_status}/>}</div>
            </div>
            <ResultDetails job={job}/>
            {canAct && (job.can_cancel || job.can_retry) && <div className="button-row">
              {job.can_cancel && <button className="button button-small" disabled={Boolean(pending)} onClick={() => setControl({ job, action: "cancel" })}>Cancel job</button>}
              {job.can_retry && <button className="button button-small" disabled={Boolean(pending)} onClick={() => setControl({ job, action: "retry" })}>Review retry</button>}
            </div>}
          </li>;
        })}
      </ul>}
    </section>
    <section className="panel" aria-labelledby="saver-native">
      <header className="panel-header"><h2 id="saver-native">Native sessions and Ponytail</h2></header>
      {state.agents.length === 0 ? <Empty>No native agents are registered.</Empty> : <ul className="saver-list">
        {state.agents.map((agent) => {
          const preference = preferences.find((entry) => entry.agent_id === agent.id);
          const run = latestRun(state.runs, agent.id);
          return <li key={agent.id} className="saver-job">
            <div className="saver-job-heading"><div><h3>{agent.name}</h3><p className="muted">{nativeName(agent.client)}</p></div><DispatchStatus agent={agent} now={now} projectPaused={state.project.paused}/></div>
            <dl className="saver-topline">
              <div><dt>Reported work</dt><dd><WorkStatus agent={agent} run={run} now={now}/></dd></div>
              <div><dt>Queued work</dt><dd>{formatCount(agent.queued)}</dd></div>
              <div><dt>Installed version</dt><dd>{preference?.installed_version ?? "Unverified"}</dd></div>
              <div><dt>Last observed mode</dt><dd>{preference?.effective ? label(preference.effective) : "Unverified"}</dd></div>
              <div><dt>Observation</dt><dd>{preference?.source ? preference.source : "Unverified"}</dd></div>
            </dl>
            {admin || state.actor.agent_id === agent.id ? <form className="saver-preference" onSubmit={(event) => saveMode(event, agent.id)}>
              <label>Requested mode<select key={preference?.requested ?? "unset"} name="mode" defaultValue={preference?.requested ?? "off"}
                aria-label={`Requested Ponytail mode for ${agent.name}`} disabled={Boolean(pending)}>
                <option value="off">Off</option><option value="lite">Lite</option><option value="full">Full</option><option value="ultra">Ultra</option>
              </select></label>
              <button type="submit" className="button button-small" disabled={Boolean(pending)}>{pending === agent.id ? "Saving…" : "Save preference"}</button>
            </form> : <p className="muted">Requested mode {label(preference?.requested ?? "off")}</p>}
          </li>;
        })}
      </ul>}
    </section>
    {control && <Modal title={control.action === "retry" ? "Retry decision job" : "Cancel decision job"} closeDisabled={Boolean(pending)} onClose={() => {
      if (!pending) { setControl(null); setActionError(""); }
    }}>
      <div className="dialog-body">
        <p>{control.action === "retry" ? "Retrying can send another billable request. The previous attempt may already have been billed." : "Cancel this job and keep its delivery history."}</p>
        <code>{control.job.id}</code>
        {actionError && <Notice tone="error" message={actionError}/>}
        <div className="dialog-actions">
          <button className="button" type="button" disabled={Boolean(pending)} onClick={() => { setControl(null); setActionError(""); }}>Keep job</button>
          <button className="button button-primary" type="button" disabled={Boolean(pending)}
            onClick={() => void change(control.job.id, `/api/saver/jobs/${encodeURIComponent(control.job.id)}/${control.action}`, "POST")}>
            {pending ? "Saving…" : control.action === "retry" ? "Queue retry" : "Cancel job"}
          </button>
        </div>
      </div>
    </Modal>}
  </div>;
}
