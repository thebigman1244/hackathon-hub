import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, type Agent, type Mutation, type Readiness, type Snapshot, type Task, url } from "./api";
import { Empty, Notice, Stamp, StateTag } from "./common";
import { ActivityLog, Diagnostics, ProjectEditor, ProjectInfo, Repository } from "./Project";
import { MessageComposer, Messages, type Draft } from "./Messages";
import { AgentEditor, ControlDialog, Team, type Control } from "./Team";
import { TaskEditor, TaskRows, WorkQueue } from "./Tasks";
import { CredentialDialog } from "./Credentials";
import { Saver } from "./Saver";
import { ActivityDashboard } from "./Activity";
import { Distribution } from "./Distribution";
import { WorkspaceNav, currentView, views } from "./WorkspaceNav";
import { Tools, Priorities, Settings } from "./Operations";
import { Files } from "./Files";
import { Reviews } from "./Reviews";
import { Memory } from "./Memory";
import { Setup, SetupOffer } from "./Setup";
import { Capacity } from "./Capacity";
import { Contracts } from "./Contracts";
import { Event as EventPlan } from "./Event";
import { Metrics } from "./Metrics";

type Stream = "connecting" | "live" | "reconnecting";
type Overlay = { kind: "task"; task?: Task } | { kind: "message"; draft: Draft } | { kind: "agent"; agent: Agent } |
  { kind: "control"; control: Control } | { kind: "project"; variant: "create" | "edit" | "decision" } |
  { kind: "credential"; extension?: boolean };

function savedTheme() {
  try {
    return localStorage.getItem("hh-theme") === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

function savedProject() {
  try {
    return sessionStorage.getItem("hh-project") ?? "";
  } catch {
    return "";
  }
}

function rememberProject(id: string) {
  try {
    if (id) sessionStorage.setItem("hh-project", id);
    else sessionStorage.removeItem("hh-project");
  } catch { /* Project switching still works in the current page. */ }
}

const taskPriority = { urgent: 0, high: 1, normal: 2, low: 3 };

export function App() {
  const [route, setView] = useState(currentView);
  const [streamRetry, setStreamRetry] = useState(0);
  const [theme, setTheme] = useState(savedTheme);
  const [projectId, setProjectId] = useState(savedProject);
  const [state, setState] = useState<Snapshot | null>(null);
  const view = route ?? "overview";
  useEffect(() => {
    const current = views.find(([id]) => view === id)?.[1];
    document.title = state ? `${current} · ${state.project.name} · Hackathon Hub` : "Hackathon Hub";
  }, [view, state?.project.name]);
  const [auth, setAuth] = useState<"checking" | "signed_out" | "signed_in">("checking");
  const [readiness, setReadiness] = useState<(Readiness & { demo: boolean }) | null>(null);
  const [stream, setStream] = useState<Stream>("connecting");
  const [online, setOnline] = useState(navigator.onLine);
  const [roundTrip, setRoundTrip] = useState<number | null>(null);
  const [serverTiming, setServerTiming] = useState<number | null>(null);
  const [refreshedAt, setRefreshedAt] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [overlay, setOverlay] = useState<Overlay | null>(null);
  const request = useRef<AbortController | null>(null);
  const requestId = useRef(0);
  const signedInActor = useRef<string | undefined>(undefined);
  const workspace = useRef<HTMLElement>(null);
  const signOut = useCallback(() => {
    request.current?.abort();
    requestId.current += 1;
    signedInActor.current = undefined;
    setState(null);
    rememberProject("");
    setProjectId("");
    setOverlay(null);
    setError("");
    setNotice("");
    setAuth("signed_out");
    setStream("connecting");
  }, []);

  const refresh = useCallback(async (selected: string) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const generation = ++requestId.current;
    const begin = performance.now();
    try {
      let measuredServerTime: number | null = null;
      const data = await api<Snapshot>(url("/api/state", selected), "GET", undefined, controller.signal,
        (duration) => { measuredServerTime = duration; });
      if (generation !== requestId.current) return;
      if (signedInActor.current && signedInActor.current !== data.actor.id) {
        signOut();
        return;
      }
      signedInActor.current = data.actor.id;
      rememberProject(data.project.id);
      setState(data);
      setRoundTrip(performance.now() - begin);
      setServerTiming(measuredServerTime);
      setRefreshedAt(new Date().toISOString());
      setError("");
      setAuth("signed_in");
    } catch (issue) {
      if (generation !== requestId.current || controller.signal.aborted) return;
      if (issue instanceof ApiError && issue.status === 401) {
        signOut();
      } else if (selected && issue instanceof ApiError && [403, 404].includes(issue.status)) {
        rememberProject("");
        setProjectId("");
      } else {
        setError(issue instanceof Error ? issue.message : "Unable to read coordinator state.");
      }
    }
  }, [signOut]);

  useEffect(() => {
    if (auth === "signed_out") return;
    void refresh(projectId);
    return () => request.current?.abort();
  }, [projectId, refresh, auth === "signed_out"]);

  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);

  const connectedProject = state?.project.id;
  useEffect(() => {
    if (!online || !connectedProject || (projectId && projectId !== connectedProject)) return;
    setStream(previous => previous === "reconnecting" ? previous : "connecting");
    const source = new EventSource(url("/api/events", connectedProject));
    // The Hub sends a cursor at least every fifteen seconds, including when idle.
    let lastMessage = Date.now();
    const recover = window.setInterval(() => {
      if (source.readyState === EventSource.CLOSED || Date.now() - lastMessage > 45000) {
        setStream("reconnecting");
        setStreamRetry(attempt => attempt + 1);
      }
    }, 5000);
    let update: number | undefined;
    source.onopen = () => {
      lastMessage = Date.now();
      setStream("live");
    };
    source.onmessage = () => {
      lastMessage = Date.now();
      if (update !== undefined) return;
      update = window.setTimeout(() => {
        update = undefined;
        void refresh(projectId);
      }, 80);
    };
    source.addEventListener("authentication", signOut);
    source.onerror = () => {
      setStream("reconnecting");
      void refresh(projectId);
    };
    return () => {
      window.clearInterval(recover);
      source.close();
      window.clearTimeout(update);
    };
  }, [connectedProject, projectId, refresh, signOut, online, streamRetry]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("hh-theme", theme); } catch { /* Theme still works for this visit. */ }
  }, [theme]);

  useEffect(() => {
    const change = () => {
      if (location.hash !== "#workspace") {
        setView(currentView());
        window.requestAnimationFrame(() => {
          workspace.current?.focus({ preventScroll: true });
          window.scrollTo(0, 0);
        });
      }
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);

  useEffect(() => {
    if (auth === "signed_in") return;
    const reset = new AbortController();
    void api<Readiness & { demo: boolean }>("/api/health", "GET", undefined, reset.signal)
      .then(setReadiness).catch(() => {});
    return () => reset.abort();
  }, [auth]);

  useEffect(() => {
    if (!notice) return;
    const delay = window.setTimeout(() => setNotice(""), 4500);
    return () => window.clearTimeout(delay);
  }, [notice]);

  const mutate: Mutation = async <T,>(path: string, method: string, body?: object) => {
    if (!online) throw new Error("Reconnect to the coordinator before saving changes.");
    try {
      const result = await api<T>(url(path, connectedProject), method, body, undefined, undefined, state?.actor.id);
      if (["/api/credentials", "/api/activity/credential", "/api/distribution/preview", "/api/distribution"].includes(path)) return result;
      await refresh(projectId);
      setNotice(outcome(path, method));
      return result;
    } catch (issue) {
      if (issue instanceof ApiError && issue.status === 401) signOut();
      if (issue instanceof ApiError && issue.status === 409 && path.startsWith("/api/tasks/")) {
        await refresh(projectId);
      }
      throw issue;
    }
  };

  function select(id: string) {
    setProjectId(id);
    setOverlay(null);
    setNotice("");
    setStream("connecting");
  }

  function themeButton() {
    return <button className="button button-quiet" type="button" onClick={() => setTheme(theme === "light" ? "dark" : "light")}>
      {theme === "light" ? "Dark theme" : "Light theme"}
    </button>;
  }

  if (auth === "signed_out") return <Login demo={readiness?.demo ?? false} theme={themeButton()} onSignIn={() => setAuth("checking")}/>;

  if (!state) return <main className="gate">
    <div className="gate-panel">
      <p className="wordmark">Hackathon Hub</p>
      <h1>{error ? "Connection unavailable" : "Connecting to the coordinator"}</h1>
      {error ? <><Notice tone="error" message={error}/><button className="button button-primary" onClick={() => void refresh(projectId)}>Retry connection</button></>
        : <p role="status" className="muted">Checking the dashboard session…</p>}
    </div>
  </main>;

  const scope = JSON.stringify([state.project.id, state.actor.id]);
  const team = state.agents;
  const queue = state.tasks.filter((task) => !["done", "cancelled"].includes(task.status))
    .sort((left, right) => taskPriority[left.priority] - taskPriority[right.priority] || right.updated_at.localeCompare(left.updated_at));
  const waiting = Boolean(projectId && projectId !== connectedProject);
  const openTask = (task: Task) => setOverlay({ kind: "task", task });
  const createTask = () => setOverlay({ kind: "task" });
  const compose = (draft: Draft) => setOverlay({ kind: "message", draft });
  const close = () => setOverlay(null);
  const control = (value: Control) => setOverlay({ kind: "control", control: value });
  const connection = online ? (error && stream === "live" ? "stale" : stream) : "offline";
  const roster = <Team key={scope} state={state} openTask={openTask} compose={compose} configure={(agent) => setOverlay({ kind: "agent", agent })} control={control}/>;
  const selectedTitle = view === "overview" ? "Team overview" : views.find(([id]) => view === id)?.[1];

  async function logout() {
    try {
      await api("/api/logout", "POST", {});
      history.replaceState(null, "", location.pathname);
      setView(undefined);
      signOut();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to sign out.");
    }
  }

  return <div className="workspace-shell">
    <a className="skip-link" href="#workspace" onClick={(event) => {
      const main = workspace.current;
      if (!main) return;
      event.preventDefault();
      main.focus({ preventScroll: true });
      main.scrollIntoView();
    }}>Skip to workspace</a>
    <aside className="rail">
      <div className="rail-brand"><span className="wordmark">Hackathon Hub</span></div>
      <div className="project-switch">
        <label htmlFor="project-select">Project</label>
        <select id="project-select" value={projectId || state.project.id} onChange={(event) => select(event.target.value)}>
          {state.projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
        </select>
        {state.actor.role === "admin" && <button className="button button-quiet" title="New project" aria-label="New project" onClick={() => setOverlay({ kind: "project", variant: "create" })}>+</button>}
      </div>
      <WorkspaceNav view={view}/>
      <div className="rail-bottom">
        {state.actor.role === "admin" && <button className="button rail-control" onClick={() => control({ action: state.project.paused ? "resume" : "pause" })} disabled={waiting}>
          {state.project.paused ? "Resume all dispatch" : "Pause all dispatch"}
        </button>}
        <div className="rail-account">
          <div><strong>{state.actor.name}</strong><span>{state.actor.role === "admin" ? "Administrator" : "Team member"}</span></div>
          <button className="button button-quiet" onClick={() => void logout()}>Sign out</button>
        </div>
      </div>
    </aside>
    <div className="workspace">
      <header className="workspace-bar">
        <p className="project-name">{state.project.name}</p>
        <div className="bar-actions">
          {state.demo && <span className="demo-tag">Demo</span>}
          <StateTag state={connection === "live" ? "live updates" : connection}/>
          {themeButton()}
        </div>
      </header>
      <main className="workspace-main" id="workspace" ref={workspace} tabIndex={-1} aria-busy={waiting}>
        {state.demo && <Notice message="Demo mode uses simulated sessions. This activity is separate from live projects."/>}
        {state.project.paused && <Notice message="Project dispatch is paused. Current turns can continue."/>}
        {["reconnecting", "offline", "stale"].includes(connection) && <p className="stale" role="status">
          {connection === "stale" ? "Snapshot may be stale." : online ? "Live updates are reconnecting." : "Browser is offline."} Last snapshot <Stamp value={refreshedAt}/>.
        </p>}
        {error && <div className="error-retry"><Notice tone="error" message={error}/><button className="button" onClick={() => void refresh(projectId)}>Retry</button>{waiting && <button className="button" onClick={() => select(state.project.id)}>Return to project</button>}</div>}
        {notice && <Notice message={notice} tone="success"/>}
        <div className="page-header">
          <h1>{selectedTitle}</h1>
          {view === "overview" && !waiting && <div className="button-row">
            <button className="button" onClick={createTask}>New task</button>
            <a className="button button-primary" href="#distribution">Distribute brief</a>
          </div>}
          {(view === "project" || view === "settings") && !waiting && state.actor.role === "admin" && Boolean(team.length) &&
            <button className="button" onClick={() => setOverlay({ kind: "credential" })}>Issue credential</button>}
        </div>
        {waiting ? <Empty>Switching projects…</Empty> : <>
          <SetupOffer key={scope} state={state} opened={view === "setup"}/>
          {view === "setup" && <Setup state={state}/>}
          {view === "overview" && <>
            <Priorities key={scope} state={state} queue={queue} open={openTask}/>
            {roster}
            <div className="overview-lower">
              <section className="panel">
                <div className="panel-header"><h2>Open work</h2><a href="#tasks">All tasks</a></div>
                {queue.length ? <TaskRows tasks={queue.slice(0, 5)} state={state} open={openTask}/> :
                  <Empty>{team.length ? "No open tasks. Create a task to assign work." : "Register the team and create a task to start dispatching work."}</Empty>}
              </section>
              <section className="panel">
                <div className="panel-header"><h2>Recent activity</h2><a href="#activity">Usage details</a></div>
                <ActivityLog events={state.events} state={state} compact/>
              </section>
            </div>
          </>}
          {view === "event" && <EventPlan key={scope} state={state}/>}
          {view === "contracts" && <Contracts key={scope} state={state}/>}
          {view === "capacity" && <Capacity key={scope} state={state}/>}
          {view === "tasks" && <WorkQueue key={scope} state={state} open={openTask} create={createTask}/>}
          {view === "distribution" && <Distribution key={scope} state={state} mutate={mutate} online={online}/>}
          {view === "messages" && <Messages key={scope} state={state} compose={compose} mutate={mutate}/>}
          {view === "reviews" && <Reviews key={scope} state={state}/>}
          {view === "files" && <Files key={scope} state={state}/>}
          {view === "memory" && <Memory key={scope} state={state}/>}
          {view === "tools" && <Tools key={scope} state={state}/>}
          {view === "settings" && <Settings key={scope} state={state} team={roster}/>}
          {view === "activity" && <div key={scope} className="stack">
            <ActivityDashboard state={state} mutate={mutate}/>
            <Metrics state={state}/>
          </div>}
          {view === "repository" && <Repository state={state}/>}
          {view === "project" && <ProjectInfo state={state} edit={() => setOverlay({ kind: "project", variant: "edit" })} record={() => setOverlay({ kind: "project", variant: "decision" })}/>}
          {view === "saver" && <Saver key={scope} state={state} mutate={mutate} issue={() => setOverlay({ kind: "credential", extension: true })}/>}
          {view === "diagnostics" && <Diagnostics state={state} stream={connection} roundTrip={roundTrip} serverTiming={serverTiming} refresh={() => void refresh(projectId)}/>}
        </>}
      </main>
    </div>
    {overlay?.kind === "task" && <TaskEditor key={overlay.task?.revision ?? "new"} task={overlay.task}
      state={state} save={mutate} onClose={close} onReload={openTask}/>}
    {overlay?.kind === "message" && <MessageComposer draft={overlay.draft} state={state} mutate={mutate} close={close}/>}
    {overlay?.kind === "agent" && <AgentEditor agent={overlay.agent} mutate={mutate} close={close}/>}
    {overlay?.kind === "control" && <ControlDialog value={overlay.control} mutate={mutate} close={close}/>}
    {overlay?.kind === "project" && <ProjectEditor variant={overlay.variant} state={state} mutate={mutate} close={close} onProject={id => { select(id); location.hash = "memory"; }}/>}
    {overlay?.kind === "credential" && <CredentialDialog agents={team} projectName={state.project.name} extension={overlay.extension} issue={mutate} onClose={close}/>}
  </div>;
}


function outcome(path: string, method: string) {
  if (path === "/api/saver") return "Saver settings saved.";
  if (path.endsWith("/cancel") && path.startsWith("/api/saver/jobs/")) return "Job cancelled.";
  if (path.endsWith("/retry") && path.startsWith("/api/saver/jobs/")) return "Retry queued.";
  if (path.startsWith("/api/tasks")) return method === "POST" ? "Task created." : "Task saved.";
  if (path === "/api/messages") return "Message stored.";
  if (path.startsWith("/api/messages/")) return "Message acknowledged.";
  if (path === "/api/decisions") return "Decision recorded.";
  if (path === "/api/projects") return "Project created.";
  if (path === "/api/project") return "Project context saved.";
  if (path.startsWith("/api/agents/")) return "Agent configuration saved.";
  return "Dispatch request recorded.";
}

function Login({ demo, theme, onSignIn }: { demo: boolean; theme: ReactNode; onSignIn: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await api("/api/login", "POST", { token: data.get("token") });
      onSignIn();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to sign in.");
    } finally {
      setBusy(false);
    }
  }
  return <main className="gate">
    <div className="gate-panel">
      <div className="gate-brand"><span className="wordmark">Hackathon Hub</span>{theme}</div>
      <h1>Sign in</h1>
      <p className="muted">Use the dashboard credential issued by your coordinator.</p>
      {demo && <Notice message="Demo server. Use its demo dashboard credential."/>}
      {error && <Notice tone="error" message={error}/>}
      <form onSubmit={submit} className="form-fields">
        <label>Dashboard credential<input type="password" name="token" required autoComplete="current-password" minLength={16} maxLength={256}/></label>
        <button type="submit" className="button button-primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </div>
  </main>;
}
