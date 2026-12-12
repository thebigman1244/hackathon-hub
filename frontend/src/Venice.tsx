import { useEffect, useState, type FormEvent } from "react";
import { api, url, type Snapshot } from "./api";
import { Notice, Stamp } from "./common";

type Profile = {
  available: boolean; configured: boolean; enabled: boolean; model: string; max_tokens: number;
  daily_usd: number; daily_requests: number; last_error: string | null; checked_at: string | null;
  verified_at: string | null; inference_at: string | null;
  usage: { requests: number; estimated_usd: number; reserved_usd: number; input_tokens: number | null;
    output_tokens: number | null; failures: number };
};
type Model = { id: string; name: string; input_usd: number; output_usd: number; context: number };
type Answer = { model: string; text: string; estimated_usd: number | null };
type Props = { onChecked?: () => void; state: Snapshot; review?: { id: string; revision: string }; onSaved?: () => void; onRunning?: (active: boolean) => void };
const money = (n: number | null) => n == null ? "Unavailable" : "$" + n.toFixed(6);

export function Venice(props: Props) {
  const { actor, project } = props.state;
  if (!["bryce-backend", "jayus-reviewer"].includes(actor.agent_id ?? "")) return null;
  return <Workspace key={[project.id, actor.id, props.review?.id].join("/")} {...props}/>;
}

function Workspace({ state, review, onSaved, onRunning, onChecked }: Props) {
  const personal = <T,>(endpoint: string, method = "GET", body?: object, signal?: AbortSignal) =>
    api<T>(endpoint, method, body, signal, undefined, state.actor.id);
  const path = (suffix = "") => url("/api/venice" + suffix, state.project.id);
  const [profile, setProfile] = useState<Profile>();
  const [catalog, setCatalog] = useState<Model[]>();
  const [search, setSearch] = useState("");
  const [answer, setAnswer] = useState<Answer>();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [version, setVersion] = useState(0);
  const endpoint = path();
  useEffect(() => {
    const abort = new AbortController();
    void personal<Profile>(endpoint, "GET", undefined, abort.signal)
      .then(setProfile).catch(e => { if (!abort.signal.aborted) setError(e.message); });
    return () => abort.abort();
  }, [endpoint, version]);

  async function perform(action: string, fn: () => Promise<void>) {
    if (busy) return;
    setBusy(action); setError(""); setMessage("");
    try { await fn(); }
    catch (e) { setError(e instanceof Error ? e.message : "Venice unavailable"); setVersion(n => n + 1); }
    finally { setBusy(""); onChecked?.(); }
  }

  async function update(change: object | null) {
    await perform("Updating connection…", async () => {
      const result = await personal<Profile>(endpoint, change ? "PATCH" : "DELETE", change ?? undefined);
      setProfile(result); setAnswer(undefined); setVersion(n => n + 1);
      if (!result.enabled || (change && "key" in change)) setCatalog(undefined);
      setMessage(change ? "Venice settings saved." : "Key removed from this Hub. Revoke it at Venice to invalidate it elsewhere.");
    });
  }

  function verify() {
    void perform("Checking key access and model availability…", async () => {
      const result = await personal<Profile>(path("/verify"), "POST", {});
      setProfile(result); setVersion(n => n + 1);
      if (result.verified_at) setMessage("Access confirmed and model listed. No inference requested.");
    });
  }

  function configure(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const key = String(data.get("key") || "").trim();
    const change = {
      enabled: data.has("enabled"), daily_usd: Number(data.get("daily_usd")),
      daily_requests: Number(data.get("daily_requests")), max_tokens: Number(data.get("max_tokens")),
    };
    event.currentTarget.querySelector<HTMLInputElement>("[name=key]")!.value = "";
    void update(key ? { ...change, key } : change);
  }

  function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!profile) return;
    const data = new FormData(event.currentTarget);
    const request = review ? { purpose: "review", review_id: review.id, revision: review.revision }
      : { purpose: data.get("purpose"), material: data.get("material") };
    setAnswer(undefined);
    void perform("Waiting for Venice…", async () => {
      onRunning?.(true);
      try {
        const result = await personal<Answer>(path("/run"), "POST", {
          ...request, authorized: data.has("authorized"), model: profile.model, request_id: crypto.randomUUID(),
        });
        if (!review) setAnswer(result);
        else { onSaved?.(); setMessage("Advisory added to the review."); }
      } finally {
        onRunning?.(false);
        setVersion(n => n + 1);
      }
    });
  }

  const options = catalog?.filter(m => (m.id + " " + m.name).toLowerCase().includes(search.trim().toLowerCase()));
  const connected = profile?.configured && profile.enabled && profile.available;
  const limited = Boolean(profile?.daily_requests && profile?.daily_usd);
  const p = profile;
  const usesClaude = state.actor.agent_id === "jayus-reviewer";
  return <section className={review ? "form-fields" : "panel"}>
    <div className="panel-header">
      <h2>{review ? "Optional Venice review" : "Venice · " + state.actor.name}</h2>
      {p && <span>{!p.available ? "Vault unavailable" : !p.configured ? "No key" : p.enabled ? "Enabled" : "Disabled"}</span>}
      <button type="button" disabled={!!busy} className="button" onClick={() => { setError(""); setVersion(n => n + 1); }}>Refresh usage</button>
    </div>
    {busy && <p role="status">{busy}</p>}
    {message && <Notice message={message} tone="success"/>}
    {error && <Notice message={error} tone="error"/>}
    {!p && !error && <p role="status">Loading Venice settings…</p>}
    {p && <fieldset className="dialog-body" disabled={!!busy}>
      {!review && <>
        <p>{usesClaude ? "Claude Code is your primary engineering client. Venice provides optional second opinions and proposed patches." : "Optional assistance. Your Codex setup stays independent."}</p>
        <p>Use a personal inference-only key with provider limits. Keep admin permissions off. Save and enable it, browse models, then verify access. Daily limits can stay at zero during setup.</p>
      </>}
      <p>Today in UTC · {p.usage.requests}/{p.daily_requests} requests, {p.usage.failures} failures · {money(p.usage.estimated_usd)} estimated, {money(p.usage.reserved_usd)} reserved · {money(p.daily_usd)} limit.</p>
      <p className="muted">Input tokens {p.usage.input_tokens ?? "unavailable"} · Output tokens {p.usage.output_tokens ?? "unavailable"} · Last check <Stamp value={p.checked_at}/></p>
      {p.last_error && <Notice message={p.last_error} tone="error"/>}
      {!p.available && <Notice message="The host must configure secure key storage first."/>}
      {!review && p.available && <form className="form-fields" onSubmit={configure} key={[p.configured,p.enabled,p.max_tokens,p.daily_requests,p.daily_usd].join("/")}>
        <label>{p.configured ? "Replace key (leave blank to keep)" : "Your Venice API key"}
          <input type="password" name="key" autoComplete="off" required={!p.configured} minLength={16} maxLength={512}/>
        </label>
        <div className="form-grid form-grid-three">
          <label>USD per day<input type="number" name="daily_usd" min={0} max={25} step="any" defaultValue={p.daily_usd} required/></label>
          <label>Requests per day<input type="number" name="daily_requests" min={0} max={100} defaultValue={p.daily_requests} required/></label>
          <label>Max output tokens<input type="number" name="max_tokens" min={64} max={4096} defaultValue={p.max_tokens} required/></label>
        </div>
        <label className="check"><input name="enabled" type="checkbox" defaultChecked={p.enabled}/>Enable my connection</label>
        <div className="button-row">
          <button className="button button-primary">Save connection and limits</button>

        </div>
      </form>}
      {!review && p.configured && <button type="button" className="button" onClick={() => {
        if (window.confirm("Remove your Venice key from the Hub? Reconnecting requires the key again.")) void update(null);
      }}>Remove key</button>}
      {(!connected || !limited) && <p>Enable your connection and set both daily limits above zero {review && <a href="#settings">in Settings</a>} before requesting inference.</p>}
      {connected && <>
        <div className="button-row">
          <p>Selected model <strong>{p.model || "None"}</strong></p>
          <button className="button" type="button" onClick={() => void perform("Loading models…", async () => {
            setCatalog((await personal<{ models: Model[] }>(path("/models"))).models);
          })}>{catalog ? "Refresh catalog" : "Browse models"}</button>
        </div>
        {options && <div className="form-fields">
          <label>Search models<input type="search" value={search} onChange={e => setSearch(e.target.value)}/></label>
          {options.length ? <label>Choose and save model · input / output per million tokens
            <select value={options.some(m => m.id === p.model) ? p.model : ""} onChange={e => void update({model:e.target.value})}>
              <option value="" disabled>Select model</option>
              {options.map(m => <option key={m.id} value={m.id}>{m.name} ({m.id}) · {money(m.input_usd)} / {money(m.output_usd)} · {m.context} context</option>)}
            </select>
          </label> : <p>No compatible models match.</p>}
        </div>}
        <div className="button-row">
          <button className="button" type="button" disabled={!p.model} onClick={verify}>Verify key and model · no inference</button>
          {p.verified_at ? <span>Access verified <Stamp value={p.verified_at}/></span> : <span>Access unverified</span>}
        </div>
        <p className="muted">Checks use your saved settings. Verification contacts Venice for key access and model availability without sending project material. Results expire after 24 hours.</p>
        <h3>Optional inference check · may incur charges</h3>
        {p.inference_at && <p>Last successful generation <Stamp value={p.inference_at}/></p>}
        <p>One authorized request also checks inference. Venice receives the task checklist and {review ? "the selected review excerpt. Findings are visible to the project." : "only the text you enter below. To check with a small request, choose Explain code and enter “Explain 1 + 1.”"}</p>
        {!review && <p>Only you receive standalone responses. Inspect proposed patches before applying them. <a href="#reviews">Open assigned reviews</a></p>}
          <form className="form-fields" onSubmit={run} onChange={event => {
            const authorization = event.currentTarget.querySelector<HTMLInputElement>("[name=authorized]");
            if (authorization && authorization !== event.nativeEvent.target) authorization.checked = false;
          }}>
            {!review && <>
              <label>Assistance<select name="purpose">
                <option value="explain">Explain code</option><option value="architecture">Architecture</option>
                <option value="backend">Backend help</option><option value="review">Code review</option>
                <option value="patch">Propose a patch</option><option value="research">Research supplied material</option>
              </select></label>
              <label>Selected material and question<textarea name="material" rows={6} required maxLength={32000}/></label>
            </>}
            <label className="check" key={[p.model,p.max_tokens,p.daily_requests,p.daily_usd,version,review?.revision].join("/")}><input type="checkbox" required name="authorized"/>I authorize sending this {review ? "review excerpt" : "material"} to Venice using my paid connection. I checked for secrets. {review && "Everyone in this project can read the findings."}</label>
            <p className="muted">The Hub reserves the full input context plus your output limit before requesting a response. Uncertain charges stay reserved for the UTC day.</p>
            <div><button className="button button-primary" disabled={!limited || !p.model}>{review ? "Send paid review request" : "Send paid request"}</button></div>
          </form>
      </>}
      {answer && <article><h3>{answer.model} · {money(answer.estimated_usd)} estimated</h3><p className="preserve">{answer.text}</p></article>}
    </fieldset>}
  </section>;
}
