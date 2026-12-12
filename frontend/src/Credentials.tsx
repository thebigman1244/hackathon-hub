import { useEffect, useRef, useState, type FormEvent } from "react";
import { type Agent, type Mutation } from "./api";
import { Modal, Notice, Stamp } from "./common";

type Issued = {
  token: string;
  kind: "agent" | "runner" | "extension";
  subject: string;
  expires_at: string;
  public_url: string;
  mcp_url: string;
};

export function CredentialDialog({ agents, projectName, extension = false, issue, onClose }: {
  agents: Agent[]; projectName: string; extension?: boolean; issue: Mutation; onClose: () => void;
}) {
  const [subject, setSubject] = useState("");
  const [issued, setIssued] = useState<Issued | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copyMessage, setCopyMessage] = useState("");
  const tokenField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (issued) tokenField.current?.focus();
  }, [issued]);

  function close() {
    if (busy) return;
    setIssued(null);
    onClose();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setError("");
    setBusy(true);
    try {
      setIssued(await issue<Issued>("/api/credentials", "POST", {
        subject: extension ? "saver-companion" : data.get("subject"),
        kind: extension ? "extension" : data.get("kind"),
        expires_days: Number(data.get("expires_days")),
      }));
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Unable to issue a credential.");
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.token);
      setCopyMessage("Credential copied.");
    } catch {
      tokenField.current?.focus();
      tokenField.current?.select();
      setCopyMessage("Clipboard access is unavailable. Copy the selected credential manually.");
    }
  }

  return <Modal title={issued ? "Credential issued" : extension ? "Issue companion credential" : "Issue project credential"} onClose={close} closeDisabled={busy}>
    {issued ? <div className="dialog-body">
      <Notice message="Save the credential securely now. It disappears when you close this dialog."/>
      <dl className="evidence-facts">
        {issued.kind !== "extension" && <div><dt>Participant</dt><dd>{agents.find((agent) => agent.id === issued.subject)?.name ?? issued.subject}</dd></div>}
        <div><dt>Project</dt><dd>{projectName}</dd></div>
        <div><dt>Expires</dt><dd><Stamp value={issued.expires_at}/></dd></div>
        {issued.kind === "agent"
          ? <div><dt>MCP URL</dt><dd><code>{issued.mcp_url}</code></dd></div>
          : <div><dt>Coordinator</dt><dd><code>{issued.public_url}</code></dd></div>}
      </dl>
      <label>{issued.kind === "agent" ? "HACKATHON_MCP_TOKEN" : issued.kind === "runner" ? "HACKATHON_RUNNER_TOKEN" : "Extension token"}
        <input ref={tokenField} value={issued.token} readOnly autoComplete="off" autoCapitalize="none" spellCheck={false}/>
      </label>
      {copyMessage && <Notice message={copyMessage}/>}
      <div className="dialog-actions">
        <button className="button" type="button" onClick={() => void copy()}>Copy credential</button>
        <button className="button button-primary" type="button" onClick={close}>Done</button>
      </div>
    </div> : <form className="dialog-body" onSubmit={submit}>
      <p className="muted">{extension ? `Pair the local Saver companion with ${projectName} using this credential.` : `This credential grants access to ${projectName} for the selected participant.`}</p>
      {error && <Notice tone="error" message={error}/>}
      <fieldset className="form-fields" disabled={busy}>
        {!extension && <label>Participant<select name="subject" value={subject} onChange={event => setSubject(event.target.value)} required>
          <option value="" disabled>Select a participant</option>
          {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
        </select></label>}
        <div className="form-grid">
          {!extension && <label>Credential type<select name="kind" key={subject}>
            <option value="agent">MCP agent</option>
            <option value="runner">Laptop runner</option>
          </select></label>}
          <label>Expires in days<input name="expires_days" type="number" min={1} max={365} defaultValue={30} required/></label>
        </div>
      </fieldset>
      <div className="dialog-actions">
        <button className="button" type="button" disabled={busy} onClick={close}>Cancel</button>
        <button className="button button-primary" type="submit" disabled={busy}>{busy ? "Issuing…" : "Issue credential"}</button>
      </div>
    </form>}
  </Modal>;
}
