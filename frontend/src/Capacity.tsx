import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, label, person, type Snapshot, url } from "./api";
import { Notice, Stamp, Status } from "./common";
import { useReading } from "./Operations";
import "./capacity.css";

const windows = ["session", "weekly", "model"] as const;
type WindowName = typeof windows[number];
type Limit = {
  scope: WindowName; model: string; unit: string;
  total: number | null; remaining: number | null; reset_at: string | null;
};
type Availability = "unknown" | "available" | "unavailable";
type Report = {
  id: string; revision: number; availability: Availability;
  limited_at: string | null; reported_at: string | null;
  limits: Limit[]; checked: Record<string, string>;
};
type Data = {
  own: Report; checks: Record<string, string>;
  team: { id: string; availability: Availability }[];
};
type Provider = {
  enabled: boolean; configured: boolean; available: boolean;
  daily_requests: number; daily_usd: number; model: string;
  usage: { requests: number; reserved_usd: number; estimated_usd: number };
};

function localDate(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function inputLimits(form: FormData): Limit[] {
  const quantity = (key: string) => form.get(key) ? Number(form.get(key)) : null;
  return windows.flatMap(scope => {
    const remaining = quantity(scope + "-remaining");
    const total = quantity(scope + "-total");
    const raw = String(form.get(scope + "-reset") || "");
    const model = scope === "model" ? String(form.get("model-id") || "").trim() : "";
    if (remaining == null && total == null && !raw && !model) return [];
    if (scope === "model" && !model) throw new Error("Enter the model ID shown in your native account.");
    if (raw && localDate(raw) !== raw) throw new Error("Choose a valid reset time in this time zone.");
    return [{scope, model, remaining, total, unit: String(form.get(scope + "-unit")),
      reset_at: raw ? new Date(raw).toISOString() : null}];
  });
}

function PersonalVenice({state}: {state: Snapshot}) {
  const {value, fallback} = useReading<Provider>(state.project.id, "/api/venice", undefined, state.actor.id);
  return <div className="capacity-optional">
    <strong>Personal Venice</strong>{" · "}
    {!value ? fallback : !value.available ? "Storage unavailable" : !value.configured ? "No connection" :
      !value.enabled ? "Disabled" : <>
        {value.model || "Select a model"} · {value.usage.requests} of {value.daily_requests} requests today (UTC).
        {" "}${value.usage.estimated_usd.toFixed(4)} estimated, ${value.usage.reserved_usd.toFixed(4)} reserved.
        Daily cap ${value.daily_usd.toFixed(2)}.
      </>}
    <p>Separate, opt-in billing. These Hub records cannot establish the provider balance. <a href="#settings">Review personal settings</a>.</p>
  </div>;
}

function Fallback({state, data}: {state: Snapshot; data: Data}) {
  const open = state.tasks.filter(t => t.owner === data.own.id && ["in_progress", "blocked", "ready"].includes(t.status));
  const options = data.team.filter(a => a.availability === "available" && a.id !== data.own.id)
    .filter(a => state.agents.some(agent => agent.id === a.id && !agent.paused && !agent.current_task && !agent.blocker && agent.connection !== "offline"));
  return <div className="capacity-hold">
    <h3>Hold new native work</h3>
    {data.own.limited_at && <p>Runner reported a limit <Stamp value={data.own.limited_at}/>.</p>}
    <p>Finish or stop any active edit safely. Save a commit or explicit working snapshot and release your editing claim before another person takes over.</p>
    {open.map(t => <p key={t.id}><strong>{t.title}</strong> · <code>{t.id} · {t.branch || "Branch needed"} · {t.commits.at(-1) || "Snapshot needed"}</code></p>)}
    <p>{options.length ? "Confirm fit and capacity with " + options.map(a => person(state.agents, a.id)).join(", ") + "." :
      "No other teammate has declared availability without a known blocker or active task. Ask the lead to replan."}{" "}
      <a href="#contracts">Record the handoff</a> and <a href="#tasks">review the task</a>.</p>
    <p>Only your next allowance report can clear a reported zero. Resume a paused runner separately. There is no automatic provider switch.</p>
  </div>;
}

function Workspace({state}: {state: Snapshot}) {
  const [data, setData] = useState<Data>();
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [saving, setSaving] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [working, setWorking] = useState<"checklist" | "report" | null>(null);
  const draftRevision = useRef<number | null>(null);
  const generation = useRef(0);
  const [stale, setStale] = useState(false);
  const path = url("/api/capacity", state.project.id);
  const actor = state.actor.id;
  const changed = state.events.reduce((n,e) => e.kind === "capacity.changed" ? Math.max(n,e.id) : n, 0);
  function edit(section: "checklist" | "report") {
    draftRevision.current = data?.own.revision ?? null;
    setWorking(section);
    setSuccess("");
  }

  function done() {
    draftRevision.current = null;
    setWorking(null);
  }

  useEffect(() => {
    const current = generation.current;
    const controller = new AbortController();
    api<Data>(path, "GET", undefined, controller.signal, undefined, actor).then(result => {
      if (controller.signal.aborted || generation.current !== current) return;
      if (draftRevision.current !== null && result.own.revision !== draftRevision.current) {
        setStale(true);
        return;
      }
      setData(result);
      setStale(false);
    }).catch(err => {
      if (!controller.signal.aborted && generation.current === current) setError(err.message || "Could not load your report.");
    });
    return () => controller.abort();
  }, [path, actor, refresh, changed]);

  function reload() {
    done();
    setError("");
    setSuccess("");
    setData(undefined);
    setRefresh(n => n+1);
  }

  async function submit(event: FormEvent<HTMLFormElement>, checklist: boolean) {
    event.preventDefault();
    if (!data || saving || stale) return;
    const fields = new FormData(event.currentTarget);
    setError("");
    setSuccess("");
    try {
      const update = checklist ? {checked: fields.getAll("checks")} : {
        availability: fields.get("availability"), limits: inputLimits(fields), confirm_resumed: fields.has("confirm"),
      };
      generation.current++;
      setSaving(true);
      const result = await api<Data>(path,"PUT",{revision: data.own.revision, ...update},undefined,undefined,actor);
      generation.current++;
      setStale(false);
      setData(result);
      done();
      setSuccess(checklist ? "Personal checklist saved." : "Availability and private limits saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save your report.");
    } finally { setSaving(false); }
  }

  const me = data?.own;
  const limited = me?.limited_at || me?.limits.some(l => l.remaining === 0 || l.total === 0);
  const unavailable = data?.team.find(a => a.id === me?.id)?.availability === "unavailable";
  return <div className="capacity stack">
    <section className="panel">
      <header className="panel-header"><h2>Team availability</h2>
        <button className="button button-small" onClick={reload} disabled={saving}>
          {working ? "Discard edits and reload" : "Refresh"}
        </button>
      </header>
      {data && <dl className="capacity-roster">{data.team.map(item =>
        <div key={item.id}><dt>{person(state.agents,item.id)}</dt>
          <dd><Status tone={item.availability === "available" ? "good" : item.availability === "unavailable" ? "warn" : "neutral"}>
            {item.availability === "unknown" ? "Unreported" : label(item.availability)}
          </Status></dd></div>
      )}</dl>}
      <p className="capacity-note">Confirm availability before assigning work. Idle sessions do not establish capacity. Peers see only your effective status for this project.</p>
      {data && unavailable && <Fallback state={state} data={data}/>}
    </section>
    {error && <Notice tone="error" message={error}/>}
    {success && <Notice tone="success" message={success}/>}
    {stale && <Notice tone="error" message="Your report changed elsewhere. Save any notes locally, then discard edits and reload."/>}
    {!data && !error && <p role="status">Loading your report…</p>}
    {data && me && <div className="capacity-grid">
      <section className="panel">
        <header className="panel-header"><h2>My native allowance</h2>
          {me.reported_at && <Stamp value={me.reported_at}/>}</header>
        <form key={me.revision} onSubmit={event => submit(event,false)} onChange={() => edit("report")}>
          <fieldset className="capacity-body" disabled={saving || stale || working === "checklist"}>
            <label>Availability for new work
              <select name="availability" defaultValue={me.availability}>
                <option value="unknown">Unreported</option>
                <option value="available">Available</option>
                <option value="unavailable">Unavailable</option>
              </select>
            </label>
            <p>Check {me.id === "bryce-backend" ? "Codex" : "Claude Code"} usage first. Enter only observed values. Leave unknowns blank. Session, weekly and active model windows are separate.</p>
            <small className="muted">Never enter keys or account identifiers. A reported zero holds new native work until you confirm renewed access. Reset times use {Intl.DateTimeFormat().resolvedOptions().timeZone}.</small>
            {windows.map(scope => {
              const row = me.limits.find(l => l.scope === scope);
              return <fieldset className="capacity-window" key={scope}>
                <legend>{scope === "model" ? "Active model" : label(scope)}</legend>
                {scope === "model" && <label>Model ID<input name="model-id" maxLength={128} defaultValue={row?.model} autoComplete="off"/></label>}
                <label>Unit<select name={scope+"-unit"} defaultValue={row?.unit ?? "percent"}>
                  {["percent","messages","tokens","requests","credits"].map(unit => <option key={unit} value={unit}>{label(unit)}</option>)}
                </select></label>
                <label>Remaining<input type="number" min={0} step="any" name={scope+"-remaining"} defaultValue={row?.remaining ?? ""}/></label>
                <label>Limit<input type="number" min={0} step="any" name={scope+"-total"} defaultValue={row?.total ?? ""}/></label>
                <label>Reset time<input type="datetime-local" name={scope+"-reset"} defaultValue={localDate(row?.reset_at)}/></label>
                {row?.reset_at && Date.parse(row.reset_at) <= Date.now() && <small className="warning-text">Reset time passed. Check your account again.</small>}
              </fieldset>;
            })}
            {limited && <label className="check"><input type="checkbox" name="confirm"/>I verified renewed access in my own account before clearing the hold.</label>}
            <div><button type="submit" className="button button-primary">Save availability and limits</button></div>
          </fieldset>
        </form>
        {["bryce-backend","jayus-reviewer"].includes(me.id) && <PersonalVenice state={state}/>}
      </section>
      <section className="panel">
        <header className="panel-header"><h2>Event morning checklist</h2>
          <strong>{Object.keys(me.checked).length} / {Object.keys(data.checks).length} saved</strong></header>
        <form key={me.revision} onSubmit={event => submit(event,true)} onChange={() => edit("checklist")}>
          <fieldset className="capacity-body" disabled={saving || stale || working === "report"}>
            <p>Personal confirmations only. These checks never trigger a provider request or mark a device verified.</p>
            <div className="button-row"><a href="#setup">Device checks</a><a href="#repository">Git</a><a href="#settings">Mac and routes</a></div>
            {Object.entries(data.checks).map(([id, text]) =>
              <label key={id} className="check capacity-check">
                <input type="checkbox" name="checks" value={id} defaultChecked={!!me.checked[id]}/>
                <span>{text}{me.checked[id] && <small><Stamp value={me.checked[id]}/></small>}</span>
              </label>)}
            <div><button type="submit" className="button button-primary">Save checklist</button></div>
          </fieldset>
        </form>
        <p className="capacity-note">If offline, keep Git work local. Record the branch, commit, contract and missing checks. Reconcile with the lead on reconnect before transferring ownership.</p>
      </section>
    </div>}
    {working && <p role="status">Save or discard your {working} edits before changing the other section.</p>}
  </div>;
}

export function Capacity({state}: {state: Snapshot}) {
  return <Workspace state={state} key={state.actor.id + "/" + state.project.id}/>;
}
