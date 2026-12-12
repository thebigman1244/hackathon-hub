import { useState } from "react";
import { githubLink, url } from "./api";
import { Notice } from "./common";
import type { Answers, Device, Profile } from "./setupTypes";

const systems = { macos: "macOS", windows: "Windows", linux: "Linux", wsl: "Windows with WSL" };
export const clients = { claude: "Claude Code", codex: "Codex" };

export function Copy({ text, title = "Copy command" }: { text: string; title?: string }) {
  const [message, setMessage] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setMessage("Copied");
    } catch {
      setMessage("Select and copy the text manually.");
    }
  }
  return <div className="setup-command">
    <pre>{text}</pre>
    <div className="button-row">
      <button type="button" className="text-button" onClick={copy}>{title}</button>
      <small role="status">{message}</small>
    </div>
  </div>;
}

type Local = { profile: Profile; device: Device };
type Editable = Local & { answers: Answers; edit: (update: Partial<Answers>) => void };
type Mode = "pair" | "check" | "repair" | "rollback" | "launch";

export function Command({ profile, device, mode, os = device.answers.os }: Local & { mode: Mode; os?: Answers["os"] }) {
  let origin = "";
  try {
    origin = new URL(profile.mcp_url).origin;
  } catch { /* Display the repair below. */ }
  if (profile.mcp_url !== origin + "/mcp" || !/^(https:\/\/[a-zA-Z0-9.-]+|http:\/\/(localhost|127\.0\.0\.1|\[::1\]))(:\d+)?$/.test(origin)
      || !/^[a-zA-Z0-9_.-]+$/.test(device.id)) {
    return <Notice tone="error" message="Ask the project administrator to check the Hub HTTPS address and device registration."/>;
  }
  const python = os === "windows" ? "py -3" : "python3";
  const run = python + " -I hub-setup.pyz --hub " + (origin.includes("[") ? '"' + origin + '"' : origin);
  const text = mode === "pair" ? run : run + " --device " + device.id + " --" + mode;
  return <Copy key={text} text={text}/>;
}

function SystemPicker({ answers, edit }: Pick<Editable, "answers" | "edit">) {
  return <label>Operating system
    <select value={answers.os} onChange={e => edit({ os: e.target.value as Answers["os"] })}>
      <option value="">Detect with helper</option>
      {Object.entries(systems).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
    </select>
  </label>;
}

export function Install({ device, profile, answers, edit, project, digest }: Editable & { project: string; digest: string }) {
  const instructions = {
    macos: "Open Terminal in the download folder.",
    windows: "Open PowerShell in the download folder. Use the Python launcher.",
    linux: "Open a terminal in the download folder. Use Python from your distribution.",
    wsl: "Move the file into your Linux home directory and open that folder inside WSL. Run all tools in that same distribution.",
  };
  const detected = device.requirements.some(r => r.id === "python" && r.checked_at);
  return <>
    <p>The helper checks this computer and sends software versions, your workspace path and check results to the Hub.
      It connects out and asks locally before changing your project or client.</p>
    {!detected && <SystemPicker answers={answers} edit={edit}/>}
    <p>Use <a href="https://www.python.org/downloads/" target="_blank" rel="noreferrer">Python 3.12 or newer</a>.{" "}
      {answers.os ? instructions[answers.os] : "Open a terminal in the download folder. Select Windows above for PowerShell instructions."}</p>
    <div><a className="button" href={url("/api/setup/helper", project)} download="hub-setup.pyz">Download hub-setup.pyz</a></div>
    {digest && <details><summary>Check the download</summary>
      <p>From the download folder, compare the resulting SHA-256 value with <code>{digest}</code>. Stop if they differ.</p>
      <Copy text={answers.os === "windows" ? "Get-FileHash .\\hub-setup.pyz -Algorithm SHA256" :
        answers.os === "macos" ? "shasum -a 256 hub-setup.pyz" : answers.os ? "sha256sum hub-setup.pyz" : "python3 -I -c \"import hashlib, pathlib; print(hashlib.sha256(pathlib.Path('hub-setup.pyz').read_bytes()).hexdigest())\""}/>
    </details>}
    <p>Run this in that folder. Enter the one-time code only at the helper’s hidden prompt. Confirm your identity and project before approving checks.</p>
    <p>When prompted, select a trusted checkout of <Repository profile={profile}/> or a new directory under an existing folder.
      You can skip this part and come back after signing in to GitHub.</p>
    <Command device={device} profile={profile} mode="pair" os={answers.os}/>
  </>;
}

export function Repository({ profile }: { profile: Profile }) {
  const repo = githubLink(profile.repo_url);
  return repo ? <a href={repo} rel="noreferrer" target="_blank">{repo}</a>
    : <span className="warning-text">Ask your administrator to confirm the GitHub repository in project settings.</span>;
}

export function Workspace({ device, profile, answers, edit }: Editable) {
  const client = clients[profile.client];
  const known = (id: string) => device.requirements.some(r => r.id === id && r.checked_at &&
    ["verified", "installed", "configured", "missing"].includes(r.status));
  const questions = [
    ["python_installed", "python", "Is Python 3.12+ installed?"],
    ["git_installed", "git", "Is Git installed?"],
    ["client_installed", "client", "Is " + client + " installed?"],
    ["authenticated", "subscription", "Signed in with your subscription?"],
    ["cloned", "repository", "Already cloned this repository?"],
  ] as const;
  return <>
    <p>Use your own GitHub account for <Repository profile={profile}/>. Choose an existing clone or a new directory inside an existing folder. Keep uncommitted changes in place.</p>
    <div className="form-grid">
      {!known("python") && <><SystemPicker answers={answers} edit={edit}/>
        <label>Architecture, if known<input value={answers.arch} maxLength={40} placeholder="arm64 or x86_64"
          onChange={e => edit({ arch: e.target.value })}/></label></>}
      <label>How will you use {client}?
        <select value={answers.interface} onChange={e => edit({ interface: e.target.value as Answers["interface"] })}>
          <option value="">Choose an interface</option>
          <option value="cli">Terminal</option><option value="editor">Editor terminal</option>
        </select>
      </label>
      {questions.map(([field, check, prompt]) => known(check) ? null : <label key={field}>{prompt}
        <select value={answers[field] == null ? "" : String(answers[field])}
          onChange={e => edit({ [field]: e.target.value === "" ? null : e.target.value === "true" })}>
          <option value="">Let the helper check</option><option value="true">Yes</option><option value="false">No</option>
        </select>
      </label>)}
    </div>
    <label>Full project directory on this device
      <input value={answers.workspace} maxLength={400} autoComplete="off" spellCheck={false}
        onChange={e => edit({ workspace: e.target.value })}/>
    </label>
    <small className="muted">Only enter a folder path. The helper confirms the remote before use. Your answers guide setup and do not count as verification.</small>
    <p>Install <a href="https://git-scm.com/install/" target="_blank" rel="noreferrer">Git</a> and{" "}
      <a href={profile.client === "codex" ? "https://developers.openai.com/codex/cli/" : "https://code.claude.com/docs/en/setup"} target="_blank" rel="noreferrer">{client}</a> if needed.
      Open <code>{profile.client}</code> and sign in using your {profile.client === "codex" ? "ChatGPT" : "Claude"} subscription.
      Keep passwords, API keys and login tokens out of setup answers.</p>
  </>;
}

export function Integrations({ profile, answers, edit }: Editable) {
  return <>
    <p>Choose tools for your role. These preferences guide the next local repair. You can skip any optional tool or change it later.</p>
    {profile.agent_id === "jayus-reviewer" && <p>For a hard bug, use ECC workflow guidance to reproduce it, write a failing regression test and make a small fix. Inspect dependencies with Graphify and use ECC review for the architecture. Keep a single set of hooks. Caveman is optional for brief updates.</p>}
    <fieldset>
      <legend>Optional integrations</legend>
      {profile.options.map(option => {
        const selected = answers.options.includes(option.id);
        return <label key={option.id} className="check setup-option">
          <input type="checkbox" checked={selected} onChange={() => edit({ options: selected
            ? answers.options.filter(id => id !== option.id) : [...answers.options, option.id] })}/>
          <span>{option.title}<small>{option.description}</small></span>
        </label>;
      })}
      {!profile.options.length && <p className="muted">This profile has no optional integrations.</p>}
    </fieldset>
    <p>Search the skill library in <a href="#tools">Tools</a> for the current task. Guidance is available without installing a pack. Check existing hooks and instructions before adding any local integration.</p>
  </>;
}
