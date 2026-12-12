import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { api, ApiError, label } from "../api";
import { Empty, Notice, Stamp, StateTag, Status } from "../common";
import { formatCost, formatCount, providerLabel } from "../saver-format";
import "../style.css";
import "./style.css";

type Provider = "openrouter" | "typesafe";
type Settings = {
  running: boolean; paused: boolean; can_quit: boolean; hub_url: string | null; project_id: string | null; project_name: string | null;
  hub_connected: boolean; provider_status: string; provider_configured: boolean; extension_configured: boolean;
  provider: Provider; model: string | null;
  limits: { daily_calls: number; per_task_calls: number; daily_budget_usd: number; project_budget_usd?: number;
    parallel_requests: number; input_usd_per_million: number; pricing_date: string };
  usage: { reserved_calls?: number; reported_input_tokens?: number; reported_output_tokens?: number;
    estimated_usd?: number; reserved_usd?: number; provider_reported_usd?: number | null };
  jobs: { job_id: string; attempt_id?: string; task_id: string | null; status: string; updated_at: string;
    retry_count: number; detail?: string | null;
    result?: { status: string; model?: string; provider?: string; reason?: string; answers?: Record<string, unknown> } }[];
  diagnostic?: string | null;
  pony_tail: Record<"codex" | "claude", { installed?: boolean; details?: string; version?: string | null }>;
};

const models = { openrouter: "typesafe/jev-1.14-20261014", typesafe: "jev-1.14.0" } as const;
const readStatus = (signal?: AbortSignal) => api<Settings>("/api/local/status", "GET", undefined, signal);
const desktopHost = ["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname);

function SetupForm({ status, busy, submit }: { status: Settings; busy: boolean; submit: (payload: object) => void }) {
  const [provider, setProvider] = useState(status.provider);

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const extension = String(fields.get("extension_token") ?? "").trim();
    const key = String(fields.get("provider_key") ?? "").trim();
    for (const field of Array.from(form.querySelectorAll<HTMLInputElement>('input[type="password"]'))) {
      field.value = "";
    }
    const payload = {
      hub_url: String(fields.get("hub_url") ?? "").trim(),
      provider,
      daily_calls: Number(fields.get("daily_calls")),
      per_task_calls: Number(fields.get("per_task_calls")),
      daily_budget_usd: Number(fields.get("daily_budget_usd")),
      project_budget_usd: Number(fields.get("project_budget_usd")),
      parallel_requests: Number(fields.get("parallel_requests")),
      input_usd_per_million: Number(fields.get("input_usd_per_million")),
      pricing_date: fields.get("pricing_date"),
      ...(extension ? { extension_token: extension } : {}),
      ...(key ? provider === "openrouter" ? { openrouter_key: key } : { typesafe_key: key } : {}),
    };
    submit(payload);
  }

  const activeProvider = provider === status.provider;
  return <section className="panel" aria-labelledby="companion-config">
    <header className="panel-header"><h2 id="companion-config">Pairing and decision settings</h2></header>
    <form className="companion-panel form-fields" onSubmit={save} autoComplete="off">
      {status.running && <p className="muted">Stop processing to change pairing, keys, or limits.</p>}
      <fieldset className="form-fields" disabled={busy || status.running}>
        <label>Hub URL
          <input name="hub_url" type="url" placeholder="https://your-hub.example" defaultValue={status.hub_url ?? ""} required/>
        </label>
        <label>Extension token
          <input name="extension_token" type="password" autoComplete="off" spellCheck={false}
            placeholder={status.extension_configured ? "Configured" : undefined}/>
        </label>
        <div className="form-grid">
          <label>Decision provider<select name="provider" value={provider} onChange={(event) => setProvider(event.target.value as Provider)}>
            <option value="openrouter">OpenRouter</option><option value="typesafe">TypeSafe directly</option>
          </select></label>
          <label>Pinned model<input name="model" readOnly value={activeProvider ? status.model || models[provider] : models[provider]}/></label>
        </div>
        <label>{providerLabel(provider)} API key
          <input key={provider} name="provider_key" type="password" autoComplete="off" spellCheck={false}
            placeholder={activeProvider && status.provider_configured ? "Configured" : undefined}/>
        </label>
        <p className="muted companion-note">Leave a credential blank to keep its current value. Credentials entered here last until the companion restarts.</p>
        <fieldset className="companion-limits form-fields">
          <legend>Limits and estimate inputs</legend>
          <div className="form-grid">
            <label>Daily calls<input name="daily_calls" type="number" min="0" max="300" step="1" defaultValue={status.limits.daily_calls} required/></label>
            <label>Calls per task<input name="per_task_calls" type="number" min="0" max="50" step="1" defaultValue={status.limits.per_task_calls} required/></label>
            <label>Daily cap in USD<input name="daily_budget_usd" type="number" min="0" max="10" step="0.000001" defaultValue={status.limits.daily_budget_usd} required/></label>
            <label>Project cap in USD<input name="project_budget_usd" type="number" min="0" max="20" step="0.000001" defaultValue={status.limits.project_budget_usd ?? 0.05} required/></label>
            <label>Parallel requests<input name="parallel_requests" type="number" min="1" max="4" step="1" defaultValue={status.limits.parallel_requests} required/></label>
            <label>USD per million input tokens<input name="input_usd_per_million" type="number" min="0.000001" max="100" step="0.000001" defaultValue={status.limits.input_usd_per_million} required/></label>
            <label>Price date<input name="pricing_date" type="date" defaultValue={status.limits.pricing_date} required/></label>
          </div>
          <p className="muted companion-note">These limits cover requests from this companion. Uncertain charges stay reserved.</p>
        </fieldset>
        <div className="button-row">
          <button className="button button-primary" type="submit">{busy ? "Saving…" : "Save settings"}</button>
        </div>
      </fieldset>
    </form>
  </section>;
}

function CompanionPanel() {
  const [status, setStatus] = useState<Settings | null>(null);
  const [error, setError] = useState("");
  const [updateError, setUpdateError] = useState("");
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState("");
  const [formVersion, setFormVersion] = useState(0);
  const [locked, setLocked] = useState(false);
  const [closed, setClosed] = useState(false);
  const activeRead = useRef<AbortController | null>(null);
  const changing = useRef(false);
  const load = useCallback(async () => {
    if (changing.current) return;
    activeRead.current?.abort();
    const request = new AbortController();
    activeRead.current = request;
    try {
      const current = await readStatus(request.signal);
      if (!request.signal.aborted) {
        setStatus(current);
        setError("");
        setLocked(false);
      }
    } catch (issue) {
      if (!request.signal.aborted) {
        if (issue instanceof ApiError && issue.status === 401) {
          setStatus(null);
          setLocked(true);
        } else {
          setError(issue instanceof Error ? issue.message : "Unable to read companion status.");
        }
      }
    }
  }, []);

  useEffect(() => {
    if (closed) return;
    void load();
    const timer = window.setInterval(() => { if (!locked && !document.hidden) void load(); }, 4500);
    return () => {
      clearInterval(timer);
      activeRead.current?.abort();
    };
  }, [load, locked, closed]);

  async function unlock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const field = event.currentTarget.elements.namedItem("access") as HTMLInputElement;
    const access = field.value.trim();
    field.value = "";
    setPending("unlock");
    setError("");
    try {
      await api("/api/local/session", "POST", { access });
      await load();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to unlock the companion.");
      field.focus();
    } finally {
      setPending("");
    }
  }

  async function update(path: string, body: object, action: string, success: string) {
    changing.current = true;
    activeRead.current?.abort();
    setPending(action);
    setNotice("");
    setUpdateError("");
    try {
      setStatus(await api<Settings>(`/api/local/${path}`, "POST", body));
      if (path === "configure") setFormVersion((version) => version + 1);
      if (action === "quit") setClosed(true);
      setNotice(success);
    } catch (issue) {
      setUpdateError(issue instanceof Error ? issue.message : "Unable to update the companion.");
    } finally {
      changing.current = false;
      setPending("");
    }
  }

  function control(action: "start" | "stop" | "pause" | "resume" | "quit") {
    const feedback = { start: "Processing started.", stop: "Processing stopped.", pause: "New jobs paused.", resume: "Processing resumed.", quit: "Companion is closing." };
    void update("control", { action }, action, feedback[action]);
  }

  if (closed) return <main className="companion-shell">
    <h1>Hackathon Hub companion</h1>
    <Notice tone="success" message="Companion is closing. Use the Mac launcher to open it again."/>
  </main>;

  const runningLabel = status?.running ? status.paused ? "Paused" : "Running" : "Stopped";
  return <main className="companion-shell">
    <header className="companion-header"><h1>Hackathon Hub companion</h1>
      {status && <div className="button-row">
        <Status tone={status.running && !status.paused ? "good" : "neutral"}>{runningLabel}</Status>
        {status.can_quit && <button className="button button-small" disabled={Boolean(pending)} onClick={() => control("quit")}>Quit app</button>}
      </div>}
    </header>
    {!status && !error && !locked && <Empty>Opening the local control panel…</Empty>}
    {locked && <section className="panel" aria-labelledby="companion-unlock">
      <header className="panel-header"><h2 id="companion-unlock">Unlock control panel</h2></header>
      <form className="companion-panel form-fields" onSubmit={(event) => void unlock(event)} autoComplete="off">
        <p className="companion-note">Enter the control code from your Mac launcher window.</p>
        {error && <Notice tone="error" message={error}/>}
        <label>Control code<input name="access" type="password" autoComplete="off" spellCheck={false} required/></label>
        <div><button className="button button-primary" type="submit" disabled={Boolean(pending)}>{pending === "unlock" ? "Unlocking…" : "Unlock"}</button></div>
      </form>
    </section>}
    {error && !locked && <div className="stack">
      <Notice tone="error" message={error}/>
      {!status && <p className="companion-note">Start the local control page from the Mac launcher.</p>}
      <div><button className="button" onClick={() => void load()}>Refresh status</button></div>
    </div>}
    {updateError && <Notice tone="error" message={updateError}/>}
    {notice && <Notice tone="success" message={notice}/>}
    {status && <>
      <section className="panel" aria-labelledby="companion-process">
        <header className="panel-header">
          <h2 id="companion-process">Processing</h2>
          <div className="button-row">
            {status.running ? <>
              <button className="button" disabled={Boolean(pending)} onClick={() => control(status.paused ? "resume" : "pause")}>{status.paused ? "Resume" : "Pause"}</button>
              <button className="button" disabled={Boolean(pending)} onClick={() => control("stop")}>Stop</button>
            </> : <button className="button button-primary" disabled={Boolean(pending) || !status.extension_configured || !status.provider_configured} onClick={() => control("start")}>Start</button>}
          </div>
        </header>
        <div className="companion-panel">
          <dl className="saver-topline">
            <div><dt>Hub</dt><dd>{status.hub_connected ? "Connected" : status.extension_configured ? "Disconnected" : "Unpaired"}</dd></div>
            <div><dt>Project</dt><dd>{status.project_name || status.project_id || "Unavailable"}</dd></div>
            <div><dt>Provider</dt><dd>{providerLabel(status.provider)}</dd></div>
            <div><dt>Provider status</dt><dd>{label(status.provider_status)}</dd></div>
          </dl>
          {status.diagnostic && <p className="companion-note muted">{status.diagnostic}</p>}
          {!status.running && (!status.extension_configured || !status.provider_configured) &&
            <p className="companion-note muted">Save the project’s extension token and the selected provider’s API key to start.</p>}
          <button className="button button-small" disabled={Boolean(pending) || !status.provider_configured}
            onClick={() => void update("provider-check", {}, "provider-check", "Provider check finished.")}>
            {pending === "provider-check" ? "Checking provider…" : "Check provider"}
          </button>
        </div>
      </section>

      <SetupForm key={formVersion} status={status} busy={Boolean(pending)} submit={(payload) =>
        void update("configure", payload, "configure", "Companion settings saved.")}/>

      <section className="panel" aria-labelledby="companion-usage">
        <header className="panel-header"><h2 id="companion-usage">Reported usage and reservations</h2></header>
        <dl className="companion-panel saver-topline">
          <div><dt>Reported input tokens</dt><dd>{formatCount(status.usage.reported_input_tokens)}</dd></div>
          <div><dt>Reported output tokens</dt><dd>{formatCount(status.usage.reported_output_tokens)}</dd></div>
          <div><dt>Estimated charge</dt><dd>{formatCost(status.usage.estimated_usd)}</dd></div>
          <div><dt>Reserved charge</dt><dd>{formatCost(status.usage.reserved_usd)}</dd></div>
          <div><dt>Reserved calls</dt><dd>{formatCount(status.usage.reserved_calls)}</dd></div>
          <div><dt>Provider charge</dt><dd>{formatCost(status.usage.provider_reported_usd)}</dd></div>
        </dl>
      </section>
      <section className="panel" aria-labelledby="companion-jobs">
        <header className="panel-header"><h2 id="companion-jobs">Recent decision jobs</h2></header>
        {status.jobs.length ? <ul className="saver-list">{status.jobs.map((job) => <li className="saver-job" key={job.attempt_id ?? job.job_id}>
          <div className="saver-job-heading"><code>{job.job_id}</code><StateTag state={job.status}/></div>
          <dl className="saver-topline">
            <div><dt>Updated</dt><dd><Stamp value={job.updated_at}/></dd></div>
            <div><dt>Task</dt><dd>{job.task_id ? <code>{job.task_id}</code> : "Project decision"}</dd></div>
            <div><dt>Retries</dt><dd>{formatCount(job.retry_count)}</dd></div>
          </dl>
          {(job.result?.reason || job.detail) && <p className="muted preserve">{job.result?.reason ?? job.detail}</p>}
          {job.result && <details className="saver-detail">
            <summary>Decision result</summary>
            <dl className="saver-topline">
              <div><dt>Outcome</dt><dd>{label(job.result.status)}</dd></div>
              <div><dt>Provider</dt><dd>{providerLabel(job.result.provider)}</dd></div>
              <div><dt>Resolved model</dt><dd>{job.result.model || "Unavailable"}</dd></div>
            </dl>
            {job.result.answers && <pre className="saver-answers">{JSON.stringify(job.result.answers, null, 2)}</pre>}
          </details>}
        </li>)}</ul> : <Empty>No jobs have reached this Mac.</Empty>}
      </section>

      <section className="panel" aria-labelledby="companion-ponytail">
        <header className="panel-header"><h2 id="companion-ponytail">Native clients on this Mac</h2>
          <button className="button" disabled={Boolean(pending)} onClick={() => void update("pony-tail", {}, "pony-tail", "Local installation check finished.")}>
            {pending === "pony-tail" ? "Checking…" : "Check Ponytail installation"}
          </button>
        </header>
        <div className="companion-panel">
          <p className="companion-note muted">Continue in your manual Codex or Claude Code session. Verify Ponytail activation inside each session.</p>
          <dl className="evidence-facts">{(["codex", "claude"] as const).map((client) => {
            const observed = status.pony_tail?.[client];
            return <div key={client}><dt>{client === "codex" ? "Codex" : "Claude Code"}</dt>
              <dd>{observed?.installed ? `${observed.version ?? "Installation found"}. Activation unverified.` : "Installation unverified."}
                {observed?.details && <p className="muted">{observed.details}</p>}</dd>
            </div>;
          })}</dl>
        </div>
      </section>
    </>}
  </main>;
}

const root = document.getElementById("root");
if (!root) throw new Error("Companion root is missing");
document.documentElement.dataset.theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
createRoot(root).render(desktopHost ? <CompanionPanel/> : <main className="companion-shell">
  <h1>Open the companion on your Mac</h1><p>Start the local control page from the Mac launcher.</p>
</main>);
