import type { AppView, RunState } from "../ipc/types";

export const STATE_LABEL: Record<RunState, string> = {
  stopped: "Stopped",
  starting: "Starting",
  running: "Running",
  stopping: "Stopping",
  external: "External",
  setup_needed: "Setup needed",
  error: "Error",
  open: "Open",
};

export function uptime(seconds: number | null): string {
  if (seconds === null) return "";
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

export function canStart(v: AppView): boolean {
  const s = v.status.state;
  return v.spec.stop && v.spec.kind !== "link" && v.spec.kind !== "terminal" &&
    v.spec.kind !== "daemonload" && (s === "stopped" || s === "error");
}

export function canStop(v: AppView): boolean {
  return v.spec.stop && (v.status.state === "running" || v.status.state === "starting");
}

/** Grace period in progress: the card shows it and a KILL may follow. */
export function isStopping(v: AppView): boolean {
  return v.status.state === "stopping";
}
