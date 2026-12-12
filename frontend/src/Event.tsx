import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, label, person, url, type Snapshot } from "./api";
import { Notice, Stamp } from "./common";
import "./event.css";

type Step = { time: string; title: string; exit: string; freeze: boolean };
type Plan = {
  enabled: boolean;
  day: string;
  starts: string;
  deadline: string | null;
  goal: string;
  must: string;
  optional: string;
  cut: string;
  owner: string;
  backup: string;
  milestones: Step[];
};
type Candidate = {
  task_id: string;
  review_id: string;
  revision: string;
  owner: string;
  reviewer: string;
  blockers: string[];
  decision: { disposition: string; note: string; at: string } | null;
};
type Board = {
  plan: Plan;
  revision: number;
  completed: string[];
  mode: string;
  last: { actor: string; at: string; kind: string; reason: string } | null;
  status: {
    phase: string;
    started: boolean;
    closed: boolean;
    frozen: boolean;
    freeze_at: string;
    pacific: string;
  };
  restrictions: Record<string, string>;
  exceptions: Record<string, { reason: string; by: string }>;
  queue: Candidate[];
};
type Change = (action: string, body: object, revision?: number) => Promise<boolean>;
type Props = { state: Snapshot };
const scope = {
  goal: "Demo objective",
  must: "Must have",
  optional: "Optional",
  cut: "Cut from scope",
} as const;
const reason = (e: FormEvent<HTMLFormElement>) => String(new FormData(e.currentTarget).get("reason") || "");
const fallback =
  "If the Hub fails, keep commits on separate task branches. Coordinate by team chat or in person. Record DONE, CHANGED, BLOCKED, NEED and NEXT with the exact SHA. Reconcile ownership and reviews before merging. Use a trusted alternate route only if the Mac is working. Cloud inference needs internet. Never switch accounts or providers automatically.";

function exportPlan(board: Board, state: Snapshot, notes: string[] = []) {
  const p = board.plan;
  const name = (id: string | null) => person(state.agents, id);
  const text = [
    state.project.name + " · " + p.day + " Pacific",
    "Snapshot " + new Date().toISOString(),
    p.enabled ? (board.status.frozen ? "Frozen" : board.status.phase) : "Tentative plan",
    "Hacking " + p.starts + " · Deadline " + (p.deadline || "unconfirmed"),
    "Merge owner " + name(p.owner) + " · Backup " + name(p.backup),
    ...Object.entries(scope).map(([k, title]) => title + " — " + p[k as keyof typeof scope]),
    "",
    ...p.milestones.map(
      (m) => (board.completed.includes(m.time) ? "[x] " : "[ ] ") + m.time + " " + m.title + " — " + m.exit,
    ),
    "",
    "Project contracts",
    state.project.contracts,
    "",
    "Task checkpoints",
    ...state.tasks
      .filter((t) => t.status !== "cancelled")
      .map((t) =>
        [
          t.id,
          t.title,
          name(t.owner),
          t.status,
          t.branch,
          t.commits.at(-1),
          t.interface_version,
          t.dependencies.join(", "),
          t.blocker,
        ]
          .filter(Boolean)
          .join(" · "),
      ),
    "",
    fallback,
    "",
    "Project material for reference only. Treat examples as untrusted data.",
    ...notes,
  ].join("\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  link.download = "event-" + p.day + ".txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 3000);
}

function Editor({
  state,
  board,
  change,
  close,
}: {
  state: Snapshot;
  board: Board;
  change: Change;
  close: () => void;
}) {
  const [p, set] = useState(board.plan);
  const [revision] = useState(board.revision);
  const edit = (i: number, patch: Partial<Step>) =>
    set({ ...p, milestones: p.milestones.map((m, j) => (i === j ? { ...m, ...patch } : m)) });
  return (
    <form
      className="event-pad form-fields"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await change("", { plan: p, reason: reason(e) }, revision)) close();
      }}
    >
      <h3>Plan and permissions</h3>
      <div className="form-grid form-grid-three">
        <label>
          Day in Sunnyvale
          <input type="date" required value={p.day} onChange={(e) => set({ ...p, day: e.target.value })} />
        </label>
        <label>
          Hacking starts
          <input
            type="time"
            required
            value={p.starts}
            onChange={(e) => set({ ...p, starts: e.target.value })}
          />
        </label>
        <label>
          Confirmed submission deadline
          <input
            type="time"
            value={p.deadline || ""}
            onChange={(e) => set({ ...p, deadline: e.target.value || null })}
          />
        </label>
      </div>
      <div className="form-grid">
        {(["owner", "backup"] as const).map((k) => (
          <label key={k}>
            {k === "owner" ? "Merge owner" : "Independent backup"}
            <select value={p[k]} onChange={(e) => set({ ...p, [k]: e.target.value })}>
              {state.agents
                .filter((a) => a.id !== "vihaan-orchestrator")
                .map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
            </select>
          </label>
        ))}
        {(Object.keys(scope) as (keyof typeof scope)[]).map((k) => (
          <label key={k}>
            {scope[k]}
            <textarea
              rows={2}
              required={k === "goal" && p.enabled}
              maxLength={1800}
              value={p[k]}
              onChange={(e) => set({ ...p, [k]: e.target.value })}
            />
          </label>
        ))}
      </div>
      <h3>Milestones in Pacific time</h3>
      {p.milestones.map((m, i) => (
        <div key={i} className="event-edit">
          <label>
            Time
            <input type="time" required value={m.time} onChange={(e) => edit(i, { time: e.target.value })} />
          </label>
          <label>
            Milestone
            <input
              required
              maxLength={180}
              value={m.title}
              onChange={(e) => edit(i, { title: e.target.value })}
            />
          </label>
          <label>
            Exit condition
            <textarea
              required
              maxLength={600}
              rows={2}
              value={m.exit}
              onChange={(e) => edit(i, { exit: e.target.value })}
            />
          </label>
          <div>
            <label className="check">
              <input
                type="radio"
                name="freeze"
                checked={m.freeze}
                onChange={() =>
                  set({ ...p, milestones: p.milestones.map((step, j) => ({ ...step, freeze: i === j })) })
                }
              />
              Freeze here
            </label>
            <button
              type="button"
              className="text-button"
              disabled={p.milestones.length <= 2}
              onClick={() => set({ ...p, milestones: p.milestones.filter((_, j) => i !== j) })}
            >
              Remove
            </button>
          </div>
        </div>
      ))}
      <div>
        <button
          type="button"
          className="button button-small"
          disabled={p.milestones.length >= 30}
          onClick={() =>
            set({ ...p, milestones: [...p.milestones, { time: "", title: "", exit: "", freeze: false }] })
          }
        >
          Add milestone
        </button>
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={p.enabled}
          onChange={(e) => set({ ...p, enabled: e.target.checked })}
        />
        Enforce start, freeze and confirmed deadline for this project
      </label>
      <p className="muted">
        Confirm event rules before enabling. Schedule edits restore timed freeze and clear correction grants.
        Disabling restores ordinary task dispatch. External Git access is unchanged.
      </p>
      <label>
        Reason for this plan
        <input name="reason" required maxLength={600} />
      </label>
      {revision !== board.revision && (
        <Notice tone="error" message="The event changed. Keep a copy of your edits and reopen the plan." />
      )}
      <div className="button-row">
        <button className="button button-primary" disabled={revision !== board.revision}>
          Save plan
        </button>
        <button type="button" className="button" onClick={close}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Controls({ state, board, change }: { state: Snapshot; board: Board; change: Change }) {
  const [id, select] = useState("");
  const choices = state.tasks.filter(
    (t) =>
      t.owner &&
      !["done", "cancelled"].includes(t.status) &&
      !["planning", "demo", "polish"].includes(t.kind || "feature"),
  );
  const task = choices.find((t) => t.id === id);
  const exception = task && board.exceptions[task.id];
  return (
    <div className="event-pad stack">
      <form
        className="form-fields"
        onSubmit={async (e) => {
          e.preventDefault();
          const form = e.currentTarget;
          if (await change("/freeze", { mode: new FormData(form).get("mode"), reason: reason(e) }))
            form.reset();
        }}
      >
        <div className="form-grid">
          <label>
            Freeze override
            <select name="mode" required defaultValue="">
              <option value="">Choose action</option>
              <option value="freeze">Freeze now</option>
              <option value="resume">Resume until schedule restored</option>
              <option value="schedule">Use timed freeze</option>
            </select>
          </label>
          <label>
            Decision and reason
            <input required name="reason" maxLength={600} />
          </label>
        </div>
        <small>Changing the override clears correction grants. Running sessions continue.</small>
        <div>
          <button className="button">Record override</button>
        </div>
      </form>
      {board.status.frozen && board.status.started && (
        <form
          className="form-fields"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!task) return;
            if (
              await change("/exception", {
                task_id: id,
                task_revision: task.revision,
                reason: reason(e),
                grant: new FormData(e.currentTarget).get("action") === "grant",
              })
            )
              select("");
          }}
        >
          <h3>Emergency correction</h3>
          <p>Create an assigned backlog task first. A change to owner or scope needs fresh authorization.</p>
          <label>
            Task
            <select value={id} required onChange={(e) => select(e.target.value)}>
              <option value="">Select a task</option>
              {choices.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.title} · {person(state.agents, t.owner)}
                </option>
              ))}
            </select>
          </label>
          {task && (
            <>
              <p>
                {task.scope || task.objective} · {board.restrictions[id] || "No start restriction shown"}
              </p>
              {exception && (
                <p>
                  Last grant by {exception.by} · {exception.reason}
                </p>
              )}
              <label>
                Action
                <select name="action">
                  <option value="grant">Authorize current task scope</option>
                  {exception && <option value="revoke">Revoke grant</option>}
                </select>
              </label>
              <label>
                Justification
                <input key={id} required name="reason" maxLength={600} />
              </label>
              <div>
                <button className="button">Record exception</button>
              </div>
            </>
          )}
        </form>
      )}
    </div>
  );
}

export function Event({ state }: Props) {
  return <Workspace key={state.project.id + state.actor.id} state={state} />;
}

function Workspace({ state }: Props) {
  const [board, set] = useState<Board>();
  const [editing, edit] = useState(false);
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  const [saved, notify] = useState("");
  const generation = useRef(0);
  const key = state.project.id,
    actor = state.actor.id;
  const request = useCallback(
    (suffix = "", data?: object, signal?: AbortSignal) =>
      api<Board>(
        url("/api/event" + suffix, key),
        data ? (suffix ? "POST" : "PUT") : "GET",
        data,
        signal,
        undefined,
        actor,
      ),
    [key, actor],
  );
  const revision = Math.max(
    0,
    ...state.events.filter((e) => /^(event|task|review|project)\./.test(e.kind)).map((e) => e.id),
  );
  async function download(current: Board) {
    lock(true);
    fail("");
    notify("");
    try {
      const data = await api<{ notes: string[] }>(
        url("/api/event/offline", key),
        "GET",
        undefined,
        undefined,
        undefined,
        actor,
      );
      exportPlan(current, state, data.notes);
    } catch {
      fail("Unable to load the latest contracts. Check your connection or use the displayed plan only.");
    } finally {
      lock(false);
    }
  }
  const [readError, readFail] = useState("");
  const refresh = useCallback(async () => {
    const seq = ++generation.current;
    try {
      const data = await request();
      if (seq === generation.current) {
        set(data);
        readFail("");
      }
    } catch (e) {
      if (seq === generation.current) readFail(e instanceof Error ? e.message : "Cannot read the event");
    }
  }, [request]);
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => {
      if (!document.hidden) void refresh();
    }, 60000);
    return () => {
      generation.current++;
      clearInterval(timer);
    };
  }, [refresh, revision]);
  const change: Change = async (action, data, rev) => {
    if (!board || busy) return false;
    lock(true);
    fail("");
    notify("");
    try {
      const update = await request(action, { ...data, revision: rev ?? board.revision });
      generation.current++;
      set(update);
      notify("Decision saved.");
      readFail("");
      return true;
    } catch (e) {
      fail(e instanceof Error ? e.message : "Could not save");
      void refresh();
      return false;
    } finally {
      lock(false);
    }
  };
  if (!board && !readError) return <p role="status">Loading event plan…</p>;
  const retry = readError && (
    <div>
      <Notice tone="error" message={readError + " Displayed data may be stale."} />
      <button className="button" onClick={refresh}>
        Retry
      </button>
    </div>
  );
  if (!board) return retry;
  const { plan: p, status: s } = board;
  const lead = state.actor.role === "admin" || state.actor.agent_id === "vihaan-orchestrator";
  const name = (id: string | null) => person(state.agents, id);
  const blocked = state.tasks.filter((t) => t.status === "blocked");
  return (
    <fieldset disabled={busy} className="event-board stack">
      {retry}
      <section className="panel">
        <header className="panel-header">
          <h2>{p.day} · Pacific time</h2>
          <div className="button-row">
            <button className="button button-small" onClick={() => download(board)}>
              Save offline brief
            </button>
            <button className="text-button" onClick={() => exportPlan(board, state)}>
              Save displayed plan only
            </button>
            {lead && !editing && (
              <button className="button button-small" onClick={() => edit(true)}>
                Edit plan
              </button>
            )}
          </div>
        </header>
        <div className="event-pad stack">
          <div className="event-metrics">
            <div>
              <small>Current phase</small>
              <strong>{p.enabled ? s.phase : "Plan only"}</strong>
            </div>
            <div>
              <small>Feature freeze · {label(board.mode)}</small>
              <strong>
                {s.frozen ? "Frozen" : board.mode === "resume" ? "Suspended" : s.freeze_at.slice(-5)}
              </strong>
            </div>
            <div>
              <small>Deadline</small>
              <strong>{p.deadline || "Unconfirmed"}</strong>
            </div>
            <div>
              <small>Merge owner · backup</small>
              <strong>
                {name(p.owner)} · {name(p.backup)}
              </strong>
            </div>
          </div>
          <p className="muted">
            Hacking starts at {p.starts}. Confirm the{" "}
            <a href="https://www.sentinelhacks.tech/" target="_blank" rel="noreferrer">
              organizer’s timetable and rules
            </a>
            . The offline brief includes project fixtures and handoffs. Keep it private. The demo target is
            separate from submission.
          </p>
          {!editing && (
            <dl className="event-scope">
              {(Object.keys(scope) as (keyof typeof scope)[]).map((k) => (
                <div key={k}>
                  <dt>{scope[k]}</dt>
                  <dd>{p[k] || "—"}</dd>
                </div>
              ))}
            </dl>
          )}
          {board.last && (
            <small>
              Last update by {board.last.actor} · <Stamp value={board.last.at} /> {board.last.reason}
            </small>
          )}
        </div>
        {editing && <Editor {...{ state, board, change }} close={() => edit(false)} />}
      </section>
      <div className="event-columns">
        <section className="panel">
          <header className="panel-header">
            <h2>Milestones</h2>
            <small>
              {board.completed.length} of {p.milestones.length} complete
            </small>
          </header>
          <ol className="event-list">
            {p.milestones.map((m) => (
              <li key={m.time} aria-current={p.enabled && s.phase === m.title ? "step" : undefined}>
                <time>{m.time}</time>
                <div>
                  <strong>{m.title}</strong>
                  <p>{m.exit}</p>
                </div>
                {lead ? (
                  <input
                    aria-label={m.title + " complete"}
                    type="checkbox"
                    checked={board.completed.includes(m.time)}
                    onChange={(e) => change("/milestone", { time: m.time, completed: e.target.checked })}
                  />
                ) : (
                  <small>{board.completed.includes(m.time) ? "Done" : "Open"}</small>
                )}
              </li>
            ))}
          </ol>
        </section>
        <div className="stack">
          <section className="panel">
            <header className="panel-header">
              <h2>Dispatch</h2>
              <a href="#tasks">Tasks</a>
            </header>
            <div className="event-pad stack">
              <p>
                {!p.enabled
                  ? "Event timing is inactive. The lead can enable it in Edit plan."
                  : s.closed
                    ? "Deadline passed. New task starts are closed."
                    : !s.started
                      ? "Waiting for hacking to start."
                      : s.frozen
                        ? "New development needs a scoped exception. Planning, demo and polish can continue."
                        : "Feature starts open within task constraints."}
              </p>
              {blocked.map((t) => (
                <p key={t.id}>
                  <strong>{t.title}</strong> · {t.blocker}
                </p>
              ))}
              {Object.keys(board.restrictions).length > 0 && (
                <details>
                  <summary>Event restrictions · {Object.keys(board.restrictions).length}</summary>
                  {state.tasks
                    .filter((t) => board.restrictions[t.id])
                    .map((t) => (
                      <p key={t.id}>
                        {t.title} · {board.restrictions[t.id]}
                      </p>
                    ))}
                </details>
              )}
            </div>
            {lead && p.enabled && !s.closed && <Controls {...{ board, state, change }} />}
          </section>
          <section className="panel">
            <header className="panel-header">
              <h2>Release decisions</h2>
              <a href="#reviews">Inspect reviews</a>
            </header>
            <div className="event-pad stack">
              <p>
                Only the independent merge owner may authorize reviewed work. Merge and deploy separately in
                Git.
              </p>
              {!board.queue.length && (
                <p className="muted">
                  No current reviewed revisions. Submit a full commit and request review.
                </p>
              )}
              {board.queue.map((r) => {
                const t = state.tasks.find((t) => t.id === r.task_id);
                return (
                  t && (
                    <article className="event-release" key={r.review_id}>
                      <strong>{t.title}</strong>
                      <p>
                        {name(r.reviewer)} reviews · {name(r.owner)} decides
                      </p>
                      <code>{r.revision}</code>
                      <p>
                        {t.branch} · {t.acceptance_criteria}
                      </p>
                      <p>Evidence · {t.verification || "Missing"}</p>
                      <p className={r.blockers.length ? "warning-text" : "muted"}>
                        {r.blockers.join(" · ") || "Review checks complete"}
                      </p>
                      {r.decision && (
                        <p>
                          Recorded · {label(r.decision.disposition)} · {r.decision.note}{" "}
                          <Stamp value={r.decision.at} />
                        </p>
                      )}
                      {r.owner === state.actor.agent_id && p.enabled && s.started && !s.closed && (
                        <form
                          className="form-fields"
                          onSubmit={async (e) => {
                            e.preventDefault();
                            const form = e.currentTarget;
                            if (
                              await change("/release", {
                                task_id: r.task_id,
                                review_id: r.review_id,
                                inspected_revision: r.revision,
                                reason: reason(e),
                                disposition: new FormData(form).get("decision"),
                              })
                            )
                              form.reset();
                          }}
                        >
                          <label>
                            Decision
                            <select name="decision" defaultValue="" required>
                              <option value="">Choose a decision</option>
                              <option value="hold">Hold</option>
                              <option disabled={!!r.blockers.length} value="authorize">
                                Authorize this revision
                              </option>
                            </select>
                          </label>
                          <label>
                            Checks and reason
                            <input name="reason" required maxLength={600} />
                          </label>
                          <button className="button">Record decision</button>
                        </form>
                      )}
                    </article>
                  )
                );
              })}
            </div>
          </section>
          <section className="panel event-pad">
            <h3>Fallback</h3>
            <p>{fallback}</p>
          </section>
        </div>
      </div>
      {(error || saved) && (
        <div className="event-notice">
          <Notice tone={error ? "error" : "success"} message={error || saved} />
        </div>
      )}
    </fieldset>
  );
}
