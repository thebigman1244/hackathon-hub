export type Answers = {
  os: "macos" | "windows" | "linux" | "wsl" | "";
  arch: string;
  interface: "cli" | "editor" | "";
  client_installed: boolean | null;
  authenticated: boolean | null;
  git_installed: boolean | null;
  python_installed: boolean | null;
  cloned: boolean | null;
  workspace: string;
  options: string[];
};

export type Requirement = {
  id: string;
  title: string;
  description: string;
  required: boolean;
  status: "missing" | "installed" | "configured" | "awaiting_activation" | "verified" |
    "unsupported" | "failed" | "manual" | "unavailable" | "outdated";
  action: string;
  version: string;
  checked_at: string | null;
};

export type Readiness = "incomplete" | "manual" | "pending" | "verified" | "outdated" | "unavailable";
export type Device = {
  id: string;
  name: string;
  answers: Answers;
  step: number;
  paired: boolean;
  paired_elsewhere: boolean;
  revoked: boolean;
  updated_at: string;
  last_verified: string | null;
  status: Readiness;
  requirements: Requirement[];
  history: { at: string; action: string }[];
  diagnostics: Record<string, boolean>;
};

export type Profile = {
  agent_id: string;
  client: "codex" | "claude";
  role: string;
  focus: string;
  version: string;
  options: { id: string; title: string; description: string }[];
  repo_url: string;
  mcp_url: string;
};

export type Center = {
  helper_sha256: string;
  profile: Profile;
  devices: Device[];
  team: { name: string; agent_id: string; status: Readiness; required: number; verified: number; last_verified: string | null }[];
};
