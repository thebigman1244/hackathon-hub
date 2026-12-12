import { useCallback, useEffect, useRef, useState } from "react";
import { api, label, url, type Snapshot } from "./api";
import { Modal, Notice, Stamp } from "./common";
import { clients, Command, Install, Integrations, Workspace } from "./SetupLocal";
import { Badge, Evidence, exportResults, LocalChecks, Summary, TeamSummary } from "./SetupReadiness";
import type { Answers, Center, Device } from "./setupTypes";
import { Venice } from "./Venice";
import "./setup.css";

type Props = { state: Snapshot };
type Pairing = { code: string; expires_at: string };
type Request = <T>(path: string, method?: string, body?: object, signal?: AbortSignal) => Promise<T>;
type Run = (action: () => Promise<void>) => Promise<void>;
const titles = ["Pair this device", "Project workspace", "Integrations", "Personal Venice", "Verify access", "Start working"];

export function setupKey(state: Snapshot) {
  return "hh-setup:" + state.actor.id + ":" + state.project.id;
}

export function Setup({ state }: Props) {
  return <ReadinessCenter key={setupKey(state)} state={state}/>;
}

function ReadinessCenter({ state }: Props) {
  const key = setupKey(state);
  const [selected, setSelected] = useState(() => {
    try { return localStorage.getItem(key) || ""; } catch { return ""; }
  });
  const [storageError, setStorageError] = useState(false);
  const [center, setCenter] = useState<Center>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loadingError, setLoadingError] = useState("");
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [revoke, setRevoke] = useState<Device>();
  const pending = useRef<AbortController | null>(null);
  const request: Request = useCallback((path, method, body, signal) =>
    api(url("/api/setup" + path, state.project.id), method, body, signal, undefined, state.actor.id),
  [state.project.id, state.actor.id]);

  const reload = useCallback(async () => {
    pending.current?.abort();
    const controller = pending.current = new AbortController();
    try {
      const data = await request<Center>("", "GET", undefined, controller.signal);
      if (!controller.signal.aborted) {
        setCenter(data);
        setLoadingError("");
      }
    } catch (reason) {
      if (!controller.signal.aborted) setLoadingError(reason instanceof Error ? reason.message : "Unable to load setup.");
    }
  }, [request]);
  const change = Math.max(0, ...state.events.filter(e => e.kind === "setup.changed").map(e => e.id));
  useEffect(() => {
    void reload();
    return () => pending.current?.abort();
  }, [change, reload]);

  const run: Run = async action => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save your changes. Try again.");
    } finally { setBusy(false); }
  };

  function select(id: string) {
    setError("");
    setAdding(false);
    setSelected(id);
    try {
      if (id) localStorage.setItem(key, id);
      else localStorage.removeItem(key);
    } catch { setStorageError(true); }
  }

  const current = center?.devices.find(d => !d.revoked && d.id === selected);
  const profile = center?.profile;
  return <div className="setup stack">
    {loadingError && <div className="stack"><Notice tone="error" message={loadingError + " Check your connection and sign-in. Saved results may be stale."}/>
      <div><button className="button" onClick={reload}>Retry</button></div>
    </div>}
    {!center && !loadingError && <p role="status">Loading your setup…</p>}
    {storageError && <Notice message="This browser cannot remember the device. Resume it by name on your next visit."/>}
    {profile && center && <>
      <section className="panel">
        <div className="panel-header">
          <h2>Welcome, {state.actor.name}</h2>
          <div className="button-row">
            <button className="button button-small" disabled={busy} onClick={reload}>Refresh status</button>
            {current && <button className="button button-small" disabled={busy} onClick={() => setAdding(!adding)}>{adding ? "Cancel" : "Add device"}</button>}
            <a href="#overview">Set up later</a>
          </div>
        </div>
        <div className="setup-pad stack">
          <div><strong>{profile.role} · {clients[profile.client]}</strong><p>{profile.focus}</p>
            <small className="muted">{state.project.name} · {profile.agent_id} · Profile {profile.version}</small>
          </div>
          {(!current || adding) && <>
            <p>Pair a computer to check your native subscription, Git workspace and Hub connection.
              Resume only the matching computer below, or register a new one.</p>
            <form className="setup-create" onSubmit={event => {
              event.preventDefault();
              void run(async () => {
                const device = await request<Device>("/devices", "POST", { name: name.trim() });
                select(device.id);
                setName("");
              });
            }}>
              <label>Device name<input required maxLength={48} autoComplete="off" value={name} placeholder="My laptop" onChange={e => setName(e.target.value)}/></label>
              <button className="button button-primary" disabled={busy || !name.trim()}>Start setup</button>
            </form>
          </>}
        </div>
      </section>
      {error && !revoke && <Notice tone="error" message={error}/>}
      {current && !adding && <Wizard key={current.id} {...{ state, center, request, run, busy, reload }} device={current}/>}
      <section className="panel">
        <header className="panel-header"><h2>Your devices</h2><small>{state.project.name}</small></header>
        {!center.devices.length && <p className="setup-pad muted">No devices registered for this project.</p>}
        {center.devices.map(device => <div key={device.id} className="setup-record">
          <div><strong>{device.name}</strong>{current?.id === device.id && " · Current"}
            <small className="muted">{[device.answers.os, device.answers.arch, device.id].filter(Boolean).join(" · ")}</small>
          </div>
          {device.revoked ? <span>Revoked</span> : <Badge status={device.status}/>}
          <Stamp value={device.updated_at}/>
          {!device.revoked && <div className="button-row">
            {(device.id !== current?.id || adding) && <button className="button button-small" disabled={busy} onClick={() => select(device.id)}>Resume here</button>}
            <button className="text-button" disabled={busy} onClick={() => { setRevoke(device); setError(""); }}>Revoke</button>
          </div>}
        </div>)}
      </section>
      {state.actor.role === "admin" && <TeamSummary team={center.team}/>}
      {revoke && <Modal title={"Revoke " + revoke.name + "?"} closeDisabled={busy} onClose={() => { if (!busy) { setRevoke(undefined); setError(""); } }}>
        <div className="setup-pad stack">
          <p>This ends the device’s Hub access for {state.project.name}. Local files remain. If you need to undo helper changes, run rollback on that computer first.</p>
          {error && <Notice tone="error" message={error}/>}
          <button className="button" disabled={busy} onClick={() => run(async () => {
            await request("/devices/" + encodeURIComponent(revoke.id), "DELETE");
            if (revoke.id === selected) select("");
            setRevoke(undefined);
          })}>Revoke device access</button>
        </div>
      </Modal>}
    </>}
  </div>;
}

type WizardProps = Props & { center: Center; device: Device; request: Request; run: Run; reload: () => Promise<void>; busy: boolean };

function Wizard({ state, center, device, request, run, reload, busy }: WizardProps) {
  const { profile } = center;
  const path = "/devices/" + encodeURIComponent(device.id);
  const [draft, setDraft] = useState<Partial<Answers>>({});
  const answers = { ...device.answers, ...draft };
  const edit = (update: Partial<Answers>) => setDraft(prev => ({ ...prev, ...update }));
  const [pair, setPair] = useState<Pairing>();
  const [feedback, setFeedback] = useState("");
  const [working, setWorking] = useState(false);
  const locked = busy || working;
  const heading = useRef<HTMLHeadingElement>(null);
  const focusNext = useRef(false);
  const steps = [0, 1, 2, ...(answers.options.includes("venice") ? [3] : []), 4, 5];
  const step = steps.includes(device.step) ? device.step : steps[0];
  const index = steps.indexOf(step);
  const required = device.requirements.filter(row => row.required);
  const verified = required.filter(row => row.status === "verified").length;
  const extras = { device, profile, answers, edit };
  const active = device.paired;
  const unverified = required.filter(row => row.status !== "verified");

  useEffect(() => {
    if (!pair) return;
    const expiry = window.setTimeout(() => setPair(undefined), Math.max(0, Date.parse(pair.expires_at) - Date.now()));
    return () => clearTimeout(expiry);
  }, [pair]);
  useEffect(() => { if (device.paired) setPair(undefined); }, [device.paired]);

  useEffect(() => {
    if (focusNext.current) {
      heading.current?.focus();
      focusNext.current = false;
    }
  }, [step]);

  function go(next: number) {
    void run(async () => {
      await request(path, "PATCH", { ...draft, step: next });
      setDraft({});
      setPair(undefined);
      setFeedback("");
      focusNext.current = true;
    });
  }

  return <>
    <section className="panel">
      <header className="panel-header">
        <h2>{device.name}</h2>
        <div className="button-row"><Badge status={device.status}/>
          <span>{verified} / {required.length} required checks</span>
          <progress value={verified} max={required.length || 1} aria-label="Required checks verified"/>
        </div>
      </header>
      {device.paired_elsewhere && <Notice message="This device is paired at a different Hub address. Return there to keep that setup or use Add device for this path. Pairing this record again replaces its previous access."/>}
      {unverified.length > 0 && <p className="panel-note">
        <strong>Needs verification</strong> · {unverified.map(row => row.title).join(", ")}
      </p>}
      <div className="setup-layout">
        <nav className="setup-steps" aria-label="Setup steps">
          {steps.map((id, position) => <button key={id} disabled={locked || id === step}
            aria-current={id === step ? "step" : undefined} onClick={() => go(id)}>
            <span>{String(position + 1).padStart(2, "0")}</span>{titles[id]}
          </button>)}
        </nav>
        <div className="setup-pad stack">
          <div><small className="muted">Step {index + 1} of {steps.length} · {steps.length - index - 1} steps left</small>
            <h2 ref={heading} tabIndex={-1}>{titles[step]}</h2></div>
          {step < 3 && <fieldset className="stack" disabled={locked}>
            {step === 0 && <>
              <p>Confirm you are <strong>{state.actor.name}</strong> on <strong>{state.project.name}</strong> using <code>{profile.agent_id}</code>. If these details differ, sign out before pairing.</p>
              {profile.agent_id === "jayus-reviewer" && <p>Engineering setup requires Claude Code. You can still read <a href="#reviews">assigned reviews</a> in the browser. Venice is a separate, optional assistant.</p>}
              {active && <Notice tone="success" message="Paired. Continue to check the detected workspace and preferences."/>}
              <Install {...extras} project={state.project.id} digest={center.helper_sha256}/>
              {active && <p>Pair again only to recover access. Using a new code replaces the old device credentials. For routine checks, choose Verify access.</p>}
              {pair && <div className="setup-pair" role="status"><strong>One-time code</strong>
                <code>{pair.code}</code><small>Expires <Stamp value={pair.expires_at}/>. Keep this code private.</small></div>}
              <div className="button-row">
                <button className="button" onClick={() => run(async () => {
                  if (Object.keys(draft).length) { await request(path, "PATCH", draft); setDraft({}); }
                  setPair(await request<Pairing>(path + "/pair", "POST", {}));
                })}>{pair ? "Replace code" : active ? "Pair again" : "Get pairing code"}</button>
                <button className="text-button" onClick={reload}>Refresh helper results</button>
              </div>
            </>}
            {step === 1 && <Workspace {...extras}/>}
            {step === 2 && <Integrations {...extras}/>}
          </fieldset>}
          {step === 3 && <>
            <p>Optional. Use your own inference-only key. Choose a model and personal limits before sharing any project material.</p>
            <Venice state={state} onChecked={reload} onRunning={setWorking}/>
          </>}
          {step === 4 && <>
            {active ? <LocalChecks profile={profile} device={device}/> :
              <div><button className="button" disabled={locked} onClick={() => go(0)}>Pair to run local checks</button></div>}
            <h3>{active && "3. "}Check collaboration</h3>
            <p>Verify project access and test task retrieval, messages, file sharing, memory and reviews with isolated examples. No teammates or paid requests are needed.</p>
            <div className="button-row">
              <button className="button button-primary" disabled={locked} onClick={() => run(async () => {
                setFeedback("");
                const result = await request<Device>(path + "/check", "POST", {});
                setFeedback(result.status === "verified" ? "All required checks passed." : "Checks recorded. Review outstanding actions below.");
              })}>{busy ? "Working…" : "Run configuration checks"}</button>
              <button className="text-button" onClick={reload} disabled={locked}>Refresh results</button>
            </div>
            {feedback && <Notice message={feedback}/>}
            {Object.entries(device.diagnostics).map(([key, ok]) => <div className="id-line" key={key}>
              <span>{label(key)}</span><strong className={ok ? "" : "warning-text"}>{ok ? "Passed" : "Failed"}</strong></div>)}
          </>}
          {step === 5 && <Summary profile={profile} device={device} state={state}/>}
          {Object.keys(draft).length > 0 && <small className="muted">Changing steps saves your answers. Save before leaving Setup.</small>}
          <div className="setup-footer">
            <button className="button" disabled={!index || locked} onClick={() => go(steps[index - 1])}>Back</button>
            {index + 1 < steps.length ?
              <button className="button button-primary" disabled={locked} onClick={() => go(steps[index + 1])}>
                {Object.keys(draft).length ? "Save and continue" : "Continue"}</button>
              : <a className="button" href="#overview">Return to dashboard</a>}
          </div>
        </div>
      </div>
    </section>
    <Evidence device={device}/>
    <section className="panel">
      <header className="panel-header"><h2>Maintenance</h2>
        <button className="button button-small" onClick={() => exportResults(device)}>Export redacted diagnostics</button>
      </header>
      <div className="setup-pad stack">
        <details><summary>Troubleshooting and recovery</summary>
          <p>If project access fails, check the signed-in account and project. Retry after reconnecting. If permissions still fail, share the redacted diagnostics with the administrator.</p>
          {answers.options.includes("venice") && <p>For a rejected Venice key, return to Personal Venice to replace it and verify again. You can continue without Venice.</p>}
          <p>If identity differs, stop the client and revoke the incorrect device. Register the right computer. For an expired code, return to Pair this device and request another.</p>
          <p>After installing tools, restart the terminal. Use Verify access to check the computer again and open Repair configuration for targeted changes.</p>
          {active && <><h3>Roll back helper changes</h3>
            <p>Run this in the helper folder and inspect the proposal. Rollback can revoke this device. Keep existing work and review any conflicts manually.</p>
            <Command profile={profile} device={device} mode="rollback"/></>}
        </details>
        <details><summary>Configuration history</summary>
          {!device.history.length && <p>No changes recorded yet.</p>}
          {device.history.map((item, i) => <div className="id-line" key={i}><span>{label(item.action)}</span><Stamp value={item.at}/></div>)}
        </details>
      </div>
    </section>
  </>;
}

export function SetupOffer({ state, opened }: Props & { opened: boolean }) {
  const [dismissed, setDismissed] = useState(opened);
  const [offer, setOffer] = useState<"start" | "resume" | "">("");
  const key = setupKey(state);
  useEffect(() => {
    if (opened) { setDismissed(true); return; }
    if (dismissed) return;
    let id = "";
    try { id = localStorage.getItem(key) || ""; } catch { /* Private browser. */ }
    if (!id) { setOffer("start"); return; }
    const controller = new AbortController();
    api<Center>(url("/api/setup", state.project.id), "GET", undefined, controller.signal, undefined, state.actor.id)
      .then(({ devices }) => {
        const device = devices.find(d => !d.revoked && d.id === id);
        if (!controller.signal.aborted) setOffer(!device ? "start" : device.status === "verified" ? "" : "resume");
      }).catch(() => { if (!controller.signal.aborted) setOffer("resume"); });
    return () => controller.abort();
  }, [key, opened, dismissed, state.actor.id, state.project.id]);
  if (!offer || opened || dismissed) return null;
  return <aside className="setup-offer" aria-label="Device setup">
    <div><strong>{state.actor.name}, {offer === "start" ? "set up this device" : "check your setup"}</strong>
      <p>{state.actor.agent_id === "jayus-reviewer" ? "Connect Claude Code for implementation and independent reviews. Venice is optional." :
        "Check your workspace, native client and team access. Optional tools can wait."}</p>
    </div>
    <div className="button-row">
      <a className="button button-primary" href="#setup">{offer === "start" ? "Start setup" : "Resume setup"}</a>
      <button className="text-button" onClick={() => setDismissed(true)}>Later</button>
    </div>
  </aside>;
}
