// Mirrors the serde shapes in launchpad-core (registry, status) and src-tauri (state, settings).

export type Kind = "app" | "web" | "service" | "terminal" | "daemonload" | "link";

export type RunState =
  | "stopped"
  | "starting"
  | "running"
  | "stopping"
  | "external"
  | "setup_needed"
  | "error"
  | "open";

export interface AppSpec {
  key: string;
  name: string;
  glyph: string;
  desc: string;
  kind: Kind;
  section: string;
  cmd: string[];
  cwd: string | null;
  url: string | null;
  probe: string | null;
  port: number | null;
  depends_on: string[];
  external_stop: boolean;
  stop: boolean;
  enabled: boolean;
}

export interface AppStatus {
  key: string;
  state: RunState;
  pid: number | null;
  external_pids: number[];
  probe_ms: number | null;
  uptime_s: number | null;
  exit_code: number | null;
  problem: string | null;
}

export interface AppView {
  spec: AppSpec;
  status: AppStatus;
}

export interface Snapshot {
  apps: AppView[];
  warnings: string[];
  root_set: boolean;
}

export interface Settings {
  rama_root: string;
  theme: "light" | "dark";
  columns: number;
  probe_interval_s: number;
  probe_timeout_ms: number;
  stop_grace_s: number;
  restart_delay_s: number;
  allow_external_stop: boolean;
  confirm_external_stop: boolean;
  confirm_stop_all: boolean;
  animations: boolean;
  log_retention_rows: number;
  tail_lines: number;
  autorestart: string[];
  autorestart_max: number;
  sort: "default" | "name" | "status";
  quit_behavior: "leave_running" | "ask" | "stop_all";
  telemetry: boolean;
}

export interface DoctorRow {
  key: string;
  name: string;
  kind: Kind;
  executable: string | null;
  interpreter_from: string | null;
  executable_found: boolean | null;
  cwd: string | null;
  cwd_found: boolean | null;
  port: number | null;
  port_state: string;
  probe: string | null;
  probe_ms: number | null;
  problem: string | null;
}

export interface DoctorReport {
  globals: [string, string][];
  rows: DoctorRow[];
}

/** Progress line for the core stack, emitted by the backend as "core-log". */
export interface CoreLog {
  key: string;
  ok: boolean;
  message: string;
}
