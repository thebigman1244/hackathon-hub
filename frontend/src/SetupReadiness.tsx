import { label } from "./api";
import { Stamp, Status } from "./common";
import { clients, Command, Copy, Repository } from "./SetupLocal";
import type { Center, Device, Profile, Readiness } from "./setupTypes";

const statuses: Record<Readiness, string> = {
  verified: "Verified ready",
  incomplete: "Setup incomplete",
  manual: "Manual actions pending",
  pending: "Runtime verification pending",
  outdated: "Configuration outdated",
  unavailable: "Temporarily unavailable",
};

export function Badge({ status }: { status: Readiness }) {
  return <Status tone={status === "verified" ? "good" : status === "incomplete" ? "neutral" : "warn"}>
    {statuses[status] || label(status)}
  </Status>;
}

export function TeamSummary({ team }: Pick<Center, "team">) {
  return <section className="panel">
    <header className="panel-header"><h2>Team readiness</h2><small className="muted">Required checks only</small></header>
    {team.map(member => <div key={member.agent_id} className="setup-record">
      <strong>{member.name}</strong><Badge status={member.status}/>
      <span>{member.verified} / {member.required} verified</span>
      {member.last_verified ? <Stamp value={member.last_verified}/> : <span className="muted">No successful check yet</span>}
    </div>)}
  </section>;
}

export function Evidence({ device }: { device: Device }) {
  return <section className="panel">
    <header className="panel-header"><h2>Check results</h2>
      <small className="muted">Last verified {device.last_verified ? <Stamp value={device.last_verified}/> : "— never"}</small>
    </header>
    {[true, false].map(required => {
      const rows = device.requirements.filter(r => r.required === required);
      if (!rows.length) return null;
      return <div key={String(required)}>
        <h3 className="setup-band">{required ? "Required" : "Optional"} · {rows.filter(r => r.status === "verified").length} of {rows.length} verified</h3>
        {rows.map(row => <div className="setup-result" key={row.id}>
          <div><strong>{row.title}</strong> {row.version && <code>{row.version}</code>}
            <small className="muted">{row.description}</small>
            {row.action && row.status !== "verified" && <p className="warning-text">{row.action}</p>}
            {["saver","ponytail"].includes(row.id) && row.status === "awaiting_activation" &&
              <Copy title="Copy activation prompt" text={`Inspect ${row.title} in this paired session. Only if you can confirm it is active, call hackathon_hub.setup_verify(device_id="${device.id}", active_skill="${row.id}"). Otherwise explain what is missing. No paid requests or changes to files.`}/>}
          </div>
          <div>
            <Status tone={row.status === "verified" ? "good" : ["failed", "manual", "missing", "outdated", "unavailable"].includes(row.status) ? "warn" : "neutral"}>
              {label(row.status)}
            </Status>
            {row.checked_at && <small><Stamp value={row.checked_at}/></small>}
          </div>
        </div>)}
      </div>;
    })}
  </section>;
}

export function exportResults(device: Device) {
  const data = {
    status: device.status, last_verified: device.last_verified,
    requirements: device.requirements.map(({ id, status, required, checked_at }) => ({ id, status, required, checked_at })),
  };
  const href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.download = "setup-diagnostics.json";
  link.href = href;
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

type Props = { device: Device; profile: Profile };

export function LocalChecks({ profile, device }: Props) {
  return <>
    <h3>1. Verify this computer</h3>
    <p>From the helper folder, check {clients[profile.client]}, the repository and MCP connection to <code>{profile.mcp_url}</code>.</p>
    <Command profile={profile} device={device} mode="check"/>
    <details open={device.requirements.some(row => ["failed", "outdated", "missing"].includes(row.status) && !["collaboration", "activation", "venice"].includes(row.id))}>
      <summary>Repair configuration</summary>
      <p>Review each proposed change in the terminal. Approve only the intended folder, integrations and device credential. Then check again.</p>
      <Command profile={profile} device={device} mode="repair"/>
    </details>
    <h3>2. Confirm the native session</h3>
    <p>After local checks pass, launch from the helper folder to use the paired credential. A separate session may use a different identity.</p>
    <Command profile={profile} device={device} mode="launch"/>
    <p>Check <code>/status</code> and <code>/mcp</code>, then send this prompt to the new {clients[profile.client]} session. This uses a turn on your subscription.</p>
    <Copy text={'Call hackathon_hub.whoami and hackathon_hub.setup_verify(device_id="' + device.id + '") for this device. Report the identity and project. Do not change project files.'} title="Copy prompt"/>
  </>;
}

export function Summary({ profile, device }: Props) {
  return <>
    <p>{profile.role} · {profile.focus}</p>
    {device.status !== "verified" && <p className="warning-text">Required checks remain. Review the results below before relying on this setup.</p>}
    {profile.agent_id === "jayus-reviewer" && <p>Hand off the branch, full commit and test evidence to Bryce or Nicholas for independent review. On their changes, inspect the exact revision and report regressions. Only the assigned human can decide a review.</p>}
    <p>Use <Repository profile={profile}/>. Confirm your <a href="#tasks">assigned task</a> and branch before editing. Keep separate work on separate branches and request a <a href="#reviews">review</a> for the exact commit.</p>
    {device.paired && <><h3>Launch {clients[profile.client]} from the helper folder</h3>
      <Command profile={profile} device={device} mode="launch"/></>}
    {device.paired && profile.agent_id === "jayus-reviewer" && device.answers.options.includes("ecc") && <>
      <h3>Start an engineering session</h3>
      <p>Paste the following into your paired Claude Code session to retrieve the selected guidance. This uses your Claude account.</p>
      <Copy title="Copy engineering prompt" text={'Call hackathon_hub.whoami and confirm jayus-reviewer and the current project before proceeding. Retrieve skill_guidance(topic="workflow") and skill_guidance(topic="review"). List my assigned tasks and review queue. For an implementation, outline a minimal reproduction, failing test, incremental fix and regression checks. For a review, identify the exact revision and check that I am independent. Do not edit files, publish decisions or call paid providers.'}/>
    </>}
    <p>Coordinate in <a href="#messages">Messages</a>, grant access in <a href="#files">Files</a> and search <a href="#memory">Memory</a> for past decisions.
      Return to Setup to recheck access or repair this device.</p>
  </>;
}
