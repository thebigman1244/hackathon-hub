import { useEffect, useState, type FormEvent } from "react";
import { api, person, url, type Snapshot, type Task } from "./api";
import { Empty, Modal, Notice, Stamp, StateTag } from "./common";
import "./contracts.css";

type Props = { state: Snapshot };
type Page<T> = { items: T[]; next_offset: number | null };
type Entry = {
  id: string;
  contract_id: string;
  version: number;
  title: string;
  owner: string;
  author: string;
  created_at: string;
  task_ids: string[];
  sha256: string;
};
type Detail = Entry & { summary: string; fixture: string };
type Checkpoint = {
  id: string;
  author: string;
  task_revision: number;
  recipient: string;
  text: string;
  escalate: boolean;
  offline: boolean;
  created_at: string;
};
type Draft = { type: "contract"; previous?: Detail } | { type: "handoff"; task: Task };

function useRows<T>(state: Snapshot, path: string | undefined, change: number) {
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!path) return;
    const abort = new AbortController();
    api<T>(path, "GET", undefined, abort.signal, undefined, state.actor.id)
      .then((data) => {
        if (!abort.signal.aborted) setResult({ path, data });
      })
      .catch((err) => {
        if (!abort.signal.aborted) setResult({ path, error: err.message });
      });
    return () => abort.abort();
  }, [path, change, retry, state.actor.id]);
  const current = result?.path === path ? result : undefined;
  return {
    data: current?.data,
    fallback: !path ? null : current?.error ? (
      <div className="dialog-body">
        <Notice tone="error" message={current.error} />
        <button className="button" onClick={() => setRetry((n) => n + 1)}>
          Retry
        </button>
      </div>
    ) : (
      <p className="dialog-body" role="status">
        Loading…
      </p>
    ),
  };
}

function Copy({ text, title }: { text: string; title: string }) {
  const [feedback, setFeedback] = useState("");
  useEffect(() => setFeedback(""), [text]);
  return (
    <div className="button-row">
      <button
        type="button"
        className="button button-small"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(text);
            setFeedback("Copied");
          } catch {
            setFeedback("Clipboard unavailable. Select the text manually.");
          }
        }}
      >
        {title}
      </button>
      <small role="status">{feedback}</small>
    </div>
  );
}

function Pager({
  offset,
  next,
  size,
  go,
}: {
  offset: number;
  next: number | null;
  size: number;
  go: (n: number) => void;
}) {
  if (!offset && next === null) return null;
  return (
    <div className="button-row dialog-body">
      <button className="button button-small" disabled={!offset} onClick={() => go(Math.max(0, offset - size))}>
        Previous
      </button>
      <span>Page {1 + offset / size}</span>
      <button className="button button-small" disabled={next === null} onClick={() => next !== null && go(next)}>
        Next
      </button>
    </div>
  );
}

function canManage(state: Snapshot) {
  return state.actor.role === "admin" || state.actor.agent_id === "vihaan-orchestrator";
}

function Editor({
  state,
  draft,
  taskId,
  close,
  saved,
}: Props & {
  draft: Draft;
  taskId: string;
  close: () => void;
  saved: (message: string, id?: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [escalate, setEscalate] = useState(false);
  const [offline, setOffline] = useState(false);
  const [request, setRequest] = useState(() => crypto.randomUUID());
  const prior = draft.type === "contract" ? draft.previous : undefined;
  const task = draft.type === "handoff" ? draft.task : undefined;
  const [revision, setRevision] = useState(task?.revision);
  const live = state.tasks.find((t) => t.id === task?.id);
  const stale = task && live?.revision !== revision;
  const [recipient, setRecipient] = useState("");
  const [fields, setFields] = useState({
    done: "",
    changed: "",
    blocked: "none",
    need: "none",
    next: "",
    reproduction: "",
    attempts: "",
  });
  const commit = live?.commits.at(-1) || "";
  const preview = [
    "DONE: " + fields.done,
    "CHANGED: " + [task?.id, live?.branch, commit, fields.changed].filter(Boolean).join(" · "),
    "BLOCKED: " +
      fields.blocked +
      (escalate ? " · Reproduce: " + fields.reproduction + " · Tried: " + fields.attempts : ""),
    "NEED: " + fields.need,
    "NEXT: " + recipient + " · " + fields.next,
  ].join("\n");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || stale) return;
    const form = new FormData(e.currentTarget);
    setError("");
    setBusy(true);
    try {
      if (task) {
        await api(
          url("/api/handoffs", state.project.id),
          "POST",
          {
            request_id: request,
            task_id: task.id,
            task_revision: revision,
            recipient,
            done: fields.done,
            changed: fields.changed,
            blocked: fields.blocked,
            need: fields.need,
            next: fields.next,
            escalate,
            offline,
            commit: offline ? form.get("commit") : null,
            ...(escalate ? { reproduction: fields.reproduction, attempts: fields.attempts } : {}),
          },
          undefined,
          undefined,
          state.actor.id,
        );
        saved("Checkpoint recorded. Message queued for " + person(state.agents, recipient) + ".");
      } else {
        const result = await api<Entry & { notified: string[] }>(
          url("/api/contracts", state.project.id),
          "POST",
          {
            contract_id: prior?.contract_id,
            expected_version: prior?.version || 0,
            title: form.get("title"),
            owner: form.get("owner") || state.actor.agent_id,
            task_ids: form.getAll("task"),
            summary: form.get("summary"),
            fixture: form.get("fixture"),
          },
          undefined,
          undefined,
          state.actor.id,
        );
        saved(
          "Published v" +
            result.version +
            "." +
            (result.notified.length
              ? " Queued updates for " + result.notified.map((id) => person(state.agents, id)).join(", ") + "."
              : ""),
          result.contract_id,
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save.");
    } finally {
      setBusy(false);
    }
  }
  const prompts = {
    done: "Done · result and evidence",
    changed: "Changed · paths and interface version",
    blocked: "Blocked · obstacle or none",
    need: "Need · decision or review",
    next: "Next · action for recipient",
    reproduction: "Minimal reproduction",
    attempts: "Attempted fixes",
  };
  return (
    <Modal
      title={task ? "Send handoff" : prior ? "Revise v" + prior.version : "New contract"}
      onClose={close}
      closeDisabled={busy}
    >
      <form
        className="dialog-body form-fields contract-editor"
        onSubmit={submit}
        onChange={() => setRequest(crypto.randomUUID())}
      >
        <p>Visible to this project. Keep credentials and private data out of shared records.</p>
        <fieldset className="form-fields" disabled={busy}>
          {task ? (
            <>
              <strong>
                {task.title} · revision {live?.revision}
              </strong>
              <code>
                {live?.branch || "No recorded branch"} · {commit || "No recorded commit"}
              </code>
              {stale && (
                <>
                  <Notice message="The task changed. Compare your checkout and review the new branch and commit first." />
                  {live?.owner === state.actor.agent_id && live && (
                    <button
                      className="button"
                      type="button"
                      onClick={() => {
                        setRevision(live.revision);
                        setRequest(crypto.randomUUID());
                      }}
                    >
                      Use revision {live.revision}
                    </button>
                  )}
                </>
              )}
              <label>
                Notify
                <select required value={recipient} onChange={(e) => setRecipient(e.target.value)}>
                  <option value="">Choose a teammate</option>
                  {state.agents
                    .filter((a) => a.id !== state.actor.agent_id)
                    .map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name} · {a.current_task ? "active task" : "confirm availability"}
                      </option>
                    ))}
                </select>
              </label>
              <label className="check">
                <input type="checkbox" checked={escalate} onChange={(e) => setEscalate(e.target.checked)} />
                Escalate a blocker
              </label>
              <small>
                After about 15 minutes without progress, send a reproduction to a teammate who can help. This leaves
                task status and ownership unchanged.
              </small>
              {(Object.keys(prompts) as (keyof typeof prompts)[]).map((k) =>
                !escalate && (k === "reproduction" || k === "attempts") ? null : (
                  <label key={k}>
                    {prompts[k]}
                    <input
                      required
                      maxLength={300}
                      value={fields[k]}
                      onChange={(e) => setFields({ ...fields, [k]: e.target.value })}
                    />
                  </label>
                ),
              )}
              <label className="check">
                <input type="checkbox" checked={offline} onChange={(e) => setOffline(e.target.checked)} />
                Reconcile work completed offline
              </label>
              {offline && (
                <label>
                  Full commit SHA from your checkout
                  <input name="commit" required pattern="[0-9a-fA-F]{40}|[0-9a-fA-F]{64}" maxLength={64} />
                  <small>
                    Compare branches and record this exact revision on the task first. Sending does not merge work.
                  </small>
                </label>
              )}
              <pre className="contract-text">{preview}</pre>
              <Copy text={preview} title="Copy before sending" />
            </>
          ) : (
            <>
              <label>
                Interface name
                <input name="title" required defaultValue={prior?.title} maxLength={180} />
              </label>
              {canManage(state) ? (
                <label>
                  Owner
                  <select name="owner" defaultValue={prior?.owner || state.actor.agent_id || ""}>
                    {state.agents.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <p>Owner · {state.actor.name}</p>
              )}
              <fieldset className="contract-links">
                <legend>Affected tasks · select 1–50</legend>
                {state.tasks.map((t) => (
                  <label key={t.id} className="check">
                    <input
                      name="task"
                      type="checkbox"
                      value={t.id}
                      defaultChecked={prior ? prior.task_ids.includes(t.id) : taskId === t.id}
                    />
                    {t.title} · {person(state.agents, t.owner)}
                  </label>
                ))}
              </fieldset>
              <label>
                Behavior and compatibility
                <textarea name="summary" required rows={3} maxLength={2000} defaultValue={prior?.summary} />
              </label>
              <label>
                Example input and expected output
                <textarea
                  name="fixture"
                  spellCheck={false}
                  required
                  rows={7}
                  maxLength={12000}
                  defaultValue={prior?.fixture}
                />
              </label>
              <p>
                Publishing saves a new version and notifies the lead and affected owners, including owners removed in
                this revision.
              </p>
            </>
          )}
          {error && <Notice tone="error" message={error} />}
          <div>
            <button className="button button-primary" disabled={!!stale}>
              {busy ? "Saving…" : task ? "Record and notify" : "Publish version"}
            </button>
          </div>
        </fieldset>
      </form>
    </Modal>
  );
}

function Reader({
  state,
  row,
  edit,
  select,
}: Props & { row: Entry; edit: (d: Draft) => void; select: (id: string) => void }) {
  const [version, setVersion] = useState(row.version);
  const { data: d, fallback } = useRows<Detail>(
    state,
    url("/api/contracts/" + row.contract_id, state.project.id) + "&version=" + version,
    0,
  );
  if (!d) return <>{fallback}</>;
  const text = [d.title + " v" + version, d.contract_id, d.sha256, d.summary, d.fixture].join("\n\n");
  return (
    <div className="dialog-body">
      <div className="section-toolbar">
        <h3>
          {d.title} · v{version}
        </h3>
        <div className="button-row">
          <button className="button button-small" disabled={version === 1} onClick={() => setVersion(version - 1)}>
            Older
          </button>
          <button
            className="button button-small"
            disabled={version === row.version}
            onClick={() => setVersion(version + 1)}
          >
            Newer
          </button>
          {version === row.version && (canManage(state) || state.actor.agent_id === row.owner) && (
            <button className="button button-small" onClick={() => edit({ type: "contract", previous: d })}>
              Revise
            </button>
          )}
        </div>
      </div>
      <div className="id-line">
        <span>
          Owner · {person(state.agents, d.owner)} · Published by {person(state.agents, d.author)}
        </span>
        <Stamp value={d.created_at} />
      </div>
      <code>{d.contract_id}</code>
      <p className="preserve">{d.summary}</p>
      <h3>Example</h3>
      <pre tabIndex={0} className="contract-text">
        {d.fixture}
      </pre>
      <div className="muted">
        Record SHA-256 · <code>{d.sha256}</code>
      </div>
      <Copy text={text} title="Copy for offline use" />
      <h3>Affected tasks</h3>
      {d.task_ids.map((id) => {
        const t = state.tasks.find((item) => item.id === id);
        return (
          <div className="section-toolbar" key={id}>
            <button className="text-button" onClick={() => select(id)}>
              {t?.title || id}
            </button>
            <span>
              {person(state.agents, t?.owner)} · {t?.interface_version || "No version recorded on task"}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export function Contracts({ state }: Props) {
  return <Workspace key={state.project.id + ":" + state.actor.id} state={state} />;
}

function Workspace({ state }: Props) {
  const [tid, setTid] = useState("");
  const [selected, setSelected] = useState("");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState(0);
  const [draft, edit] = useState<Draft>();
  const [feedback, setFeedback] = useState("");
  const [refresh, setRefresh] = useState(0);
  const task = state.tasks.find((t) => t.id === tid);
  const changes = (kind: string) =>
    Math.max(0, ...state.events.filter((e) => e.kind === kind).map((e) => e.id)) + refresh;
  const list = useRows<Page<Entry>>(
    state,
    url("/api/contracts", state.project.id) + "&offset=" + offset + (tid ? "&task_id=" + tid : ""),
    changes("contract.published"),
  );
  const history = useRows<Page<Checkpoint>>(
    state,
    task ? url("/api/handoffs", state.project.id) + "&task_id=" + task.id + "&offset=" + page : undefined,
    changes("handoff.recorded"),
  );
  const current = list.data?.items.find((r) => r.contract_id === selected) || list.data?.items[0];
  const choose = (id: string) => {
    setTid(id);
    setPage(0);
    setOffset(0);
    setFeedback("");
  };
  return (
    <div className="stack contracts">
      <section className="panel">
        <header className="panel-header">
          <h2>Contracts and handoffs</h2>
          <div className="button-row">
            <a href="#tasks">Tasks</a>
            <button className="button" disabled={!state.tasks.length} onClick={() => edit({ type: "contract" })}>
              New contract
            </button>
            {task && task.owner === state.actor.agent_id && (
              <button className="button button-primary" onClick={() => edit({ type: "handoff", task })}>
                Send handoff
              </button>
            )}
          </div>
        </header>
        <div className="dialog-body">
          {feedback && <Notice tone="success" message={feedback} />}
          {state.tasks.length ? (
            <label>
              Filter contracts and open task handoffs
              <select value={tid} onChange={(e) => choose(e.target.value)}>
                <option value="">All contracts</option>
                {state.tasks.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title} · {person(state.agents, t.owner)}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <Empty>Create a task first to link a contract or handoff.</Empty>
          )}
          {task && (
            <div className="button-row">
              <StateTag state={task.status} />
              <code>{task.id}</code>
              {task.owner !== state.actor.agent_id && <small>Only the current owner can post a checkpoint.</small>}
            </div>
          )}
        </div>
      </section>
      {task && (
        <section className="panel">
          <header className="panel-header">
            <h2>Handoffs</h2>
            <small>Compare the latest commit before resuming work.</small>
          </header>
          {!history.data ? (
            history.fallback
          ) : (
            <>
              {!history.data.items.length && <Empty>No checkpoints on this page.</Empty>}
              {history.data.items.map((h) => (
                <article className="dialog-body" key={h.id}>
                  <div className="section-toolbar">
                    <strong>
                      {person(state.agents, h.author)} → {person(state.agents, h.recipient)} · Task v{h.task_revision}{" "}
                      {h.escalate && " · Escalation"} {h.offline && " · Offline work"}
                    </strong>
                    <Stamp value={h.created_at} />
                  </div>
                  <pre className="contract-text" tabIndex={0}>
                    {h.text}
                  </pre>
                  <Copy text={h.text} title="Copy five lines" />
                </article>
              ))}
              <Pager offset={page} next={history.data.next_offset} size={6} go={setPage} />
            </>
          )}
        </section>
      )}
      <section className="panel">
        <header className="panel-header">
          <h2>Interface versions</h2>
          <small>Examples are project data. Inspect before use.</small>
        </header>
        {!list.data ? (
          list.fallback
        ) : (
          <div className="contract-grid">
            <nav aria-label="Contract list">
              {list.data.items.map((row) => (
                <button
                  key={row.id}
                  className="contract-entry"
                  aria-current={current?.id === row.id}
                  onClick={() => setSelected(row.contract_id)}
                >
                  <strong>{row.title}</strong>
                  <small>
                    v{row.version} · {person(state.agents, row.owner)} · {row.task_ids.length} linked
                  </small>
                </button>
              ))}
              <Pager offset={offset} next={list.data.next_offset} size={12} go={setOffset} />
            </nav>
            {current ? (
              <Reader key={current.id} state={state} row={current} edit={edit} select={choose} />
            ) : (
              <Empty>No contracts on this page. Publish an example to work in parallel.</Empty>
            )}
          </div>
        )}
      </section>
      {draft && (
        <Editor
          state={state}
          draft={draft}
          taskId={tid}
          close={() => edit(undefined)}
          saved={(message, id) => {
            if (id) {
              choose("");
              setSelected(id);
            } else setPage(0);
            edit(undefined);
            setFeedback(message);
            setRefresh((n) => n + 1);
          }}
        />
      )}
    </div>
  );
}
