import { FileLink } from "./Files";
import { useRef, useState, type FormEvent } from "react";
import { label, messageTypes, person, type Message, type MessageType, type Mutation, type Snapshot } from "./api";
import { Empty, Modal, Notice, Stamp, StateTag } from "./common";

export type Draft = { recipient?: string; type?: MessageType; reply?: Message };

function delivery(message: Message) {
  if (message.acted_at) return { state: "action reported", date: message.acted_at };
  if (message.acknowledged_at) return { state: "acknowledged", date: message.acknowledged_at };
  if (message.delivered_at) return { state: "delivered", date: message.delivered_at };
  return { state: "stored", date: message.created_at };
}

export function Messages({ state, compose, mutate }: {
  state: Snapshot; compose: (draft: Draft) => void; mutate: Mutation;
}) {
  const [search, setSearch] = useState("");
  const [agent, setAgent] = useState("");
  const [type, setType] = useState("");
  const [task, setTask] = useState("");
  const [ackPending, setAckPending] = useState("");
  const [error, setError] = useState("");
  const messages = state.messages
    .filter(message => message.body.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
    .filter((message) => (!type || message.type === type) && (!task || message.task_id === task) &&
      (!agent || message.sender === agent || message.recipient === agent))
    .sort((left, right) => right.created_at.localeCompare(left.created_at));
  const messagesById = new Map(state.messages.map((message) => [message.id, message]));

  async function acknowledge(id: string) {
    setAckPending(id);
    setError("");
    try {
      await mutate(`/api/messages/${encodeURIComponent(id)}/ack`, "POST", {});
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to acknowledge message.");
    } finally {
      setAckPending("");
    }
  }

  return <>
    <div className="section-toolbar">
      <div className="filter-row">
        <label>Search messages<input type="search" value={search} onChange={event => setSearch(event.target.value)}/></label>
        <label>Participant<select value={agent} onChange={(event) => setAgent(event.target.value)}>
          <option value="">Everyone</option>{state.agents.map((value) => <option key={value.id} value={value.id}>{value.name}</option>)}
        </select></label>
        <label>Type<select value={type} onChange={(event) => setType(event.target.value)}>
          <option value="">All types</option>{messageTypes.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select></label>
        <label>Task<select value={task} onChange={(event) => setTask(event.target.value)}>
          <option value="">All tasks</option>{state.tasks.map((value) => <option key={value.id} value={value.id}>{value.title}</option>)}
        </select></label>
      </div>
      <button className="button button-primary" onClick={() => compose({})}>New message</button>
    </div>
    {error && <Notice tone="error" message={error}/>}
    <div className="panel">
      {messages.length ? <ol className="record-list message-list">
        {messages.map((message) => {
          const status = delivery(message);
          const linkedTask = state.tasks.find((value) => value.id === message.task_id);
          const parent = message.reply_to ? messagesById.get(message.reply_to) : undefined;
          const addressedToMe = [state.actor.agent_id, state.actor.id].includes(message.recipient);
          const canReply = addressedToMe && message.sender !== state.actor.id;
          const canAck = !message.acknowledged_at && addressedToMe;
          return <li className="message-row" key={message.id}>
            <div className="message-meta">
              <div><strong>{person(state.agents, message.sender, state.actor)}</strong>
                <span className="muted"> to </span>{person(state.agents, message.recipient, state.actor)}
              </div>
              <Stamp value={message.created_at}/>
            </div>
            <div className="tag-row"><StateTag state={message.type}/>{linkedTask && <span className="muted">{linkedTask.title}</span>}</div>
            {message.reply_to && <div className="reply-context">
              {parent ? <>Reply to {person(state.agents, parent.sender, state.actor)} <span>{parent.body}</span></> : <>Reply to <code>{message.reply_to}</code></>}
            </div>}
            <p className="preserve">{message.body}</p>
            <FileLink project={state.project.id} kind="message" id={message.id}/>
            <footer className="message-meta message-footer">
              <div className="tag-row"><StateTag state={status.state}/><Stamp value={status.date}/></div>
              {(canReply || canAck) && <div className="button-row">
                {canAck && <button className="button button-small" onClick={() => void acknowledge(message.id)} disabled={Boolean(ackPending)}>
                  {ackPending === message.id ? "Acknowledging…" : "Acknowledge"}
                </button>}
                {canReply && <button className="button button-small" onClick={() => compose({ recipient: message.sender, type: "reply", reply: message })}>Reply</button>}
              </div>}
            </footer>
            <details>
              <summary>Delivery details</summary>
              <dl className="evidence-facts">
                <div><dt>Stored</dt><dd><Stamp value={message.created_at}/></dd></div>
                <div><dt>Delivered</dt><dd><Stamp value={message.delivered_at}/>{message.delivery_ms != null && <span className="muted"> / {message.delivery_ms} ms after storage</span>}</dd></div>
                <div><dt>Acknowledged</dt><dd><Stamp value={message.acknowledged_at}/>{message.acknowledgment_ms != null && <span className="muted"> / {message.acknowledgment_ms} ms after storage</span>}</dd></div>
                <div><dt>Action reported</dt><dd><Stamp value={message.acted_at}/></dd></div>
              </dl>
            </details>
          </li>;
        })}
      </ol> : <Empty>{state.messages.length ? "No messages match these filters." : "There are no messages in this project. Send a note, request, or handoff to an agent."}</Empty>}
    </div>
  </>;
}

export function MessageComposer({ state, draft, close, mutate }: {
  state: Snapshot; draft: Draft; close: () => void; mutate: Mutation;
}) {
  const attempt = useRef<{payload: string; id: string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const body = {
        recipient: data.get("recipient") || draft.recipient,
        type: data.get("type") || draft.type,
        task_id: draft.reply ? draft.reply.task_id : data.get("task_id") || null,
        body: data.get("body"),
        reply_to: draft.reply?.id ?? null,
      };
      const payload = JSON.stringify(body);
      if (attempt.current?.payload !== payload) attempt.current = {payload, id: crypto.randomUUID()};
      await mutate("/api/messages", "POST", {...body, request_id: attempt.current.id});
      close();
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : "Unable to send message.");
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={draft.reply ? "Reply to message" : "New message"} onClose={close}>
    <form onSubmit={submit} className="dialog-body">
      {error && <Notice tone="error" message={error}/>}
      {draft.reply && <p className="reply-context preserve">{draft.reply.body}</p>}
      <fieldset disabled={busy} className="form-fields">
        <div className="form-grid">
          <label>Recipient<select name="recipient" required defaultValue={draft.recipient ?? ""} disabled={Boolean(draft.reply)}>
            <option value="" disabled>Select an agent</option>
            {draft.reply && draft.recipient && !state.agents.some((agent) => agent.id === draft.recipient) && <option value={draft.recipient}>{draft.recipient}</option>}
            {state.agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
          </select></label>
          <label>Message type<select name="type" defaultValue={draft.type ?? "note"} disabled={Boolean(draft.reply)}>
            {messageTypes.filter(type => type !== "reply" || Boolean(draft.reply)).map((type) => <option key={type} value={type}>{label(type)}</option>)}
          </select></label>
        </div>
        <label>Related task<select name="task_id" disabled={Boolean(draft.reply)} defaultValue={draft.reply?.task_id ?? ""}>
          <option value="">No task</option>{state.tasks.map((task) => <option key={task.id} value={task.id}>{task.title}</option>)}
        </select></label>
        <label>Message<textarea name="body" rows={5} maxLength={8000} required/></label>
      </fieldset>
      <div className="dialog-actions">
        <button className="button" type="button" onClick={close}>Cancel</button>
        <button className="button button-primary" type="submit" disabled={busy}>{busy ? "Sending…" : "Send message"}</button>
      </div>
    </form>
  </Modal>;
}
