import { invoke } from "@tauri-apps/api/core";
import type { DoctorReport, Settings, Snapshot } from "./types";

/** Typed wrappers around the Tauri commands in src-tauri/src/commands. */
export const api = {
  getSnapshot: () => invoke<Snapshot>("get_snapshot"),
  startApp: (key: string) => invoke<number>("start_app", { key }),
  stopApp: (key: string, external = false, confirmed = false) =>
    invoke<number[]>("stop_app", { key, external, confirmed }),
  getSettings: () => invoke<Settings>("get_settings"),
  updateSettings: (patch: Partial<Settings>) => invoke<Settings>("update_settings", { patch }),
  openFolderPicker: () => invoke<string | null>("open_folder_picker"),
  tailLog: (key: string, lines?: number) => invoke<string>("tail_log", { key, lines }),
  /** Starts in the background; progress arrives as "core-log" and "snapshot" events. */
  startCore: () => invoke<void>("start_core"),
  stopCore: () => invoke<string[]>("stop_core"),
  runDoctor: () => invoke<DoctorReport>("run_doctor"),
};

export function errorText(err: unknown): string {
  return typeof err === "string" ? err : err instanceof Error ? err.message : String(err);
}
