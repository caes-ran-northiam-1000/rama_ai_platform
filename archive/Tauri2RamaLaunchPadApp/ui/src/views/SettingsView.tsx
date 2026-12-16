import { useState } from "react";
import { api, errorText } from "../ipc/commands";
import type { DoctorReport, Settings } from "../ipc/types";

interface Props {
  settings: Settings | null;
  onSaved: (next: Settings) => void;
  onError: (text: string) => void;
}

export default function SettingsView({ settings, onSaved, onError }: Props) {
  const [root, setRoot] = useState<string | null>(null);
  const [report, setReport] = useState<DoctorReport | null>(null);

  async function runDoctor() {
    try {
      setReport(await api.runDoctor());
    } catch (e) {
      onError(errorText(e));
    }
  }

  if (!settings) return <p className="muted">Loading settings…</p>;

  async function save(patch: Partial<Settings>) {
    try {
      onSaved(await api.updateSettings(patch));
    } catch (e) {
      onError(errorText(e));
    }
  }

  async function browseFolder() {
    try {
      const path = await api.openFolderPicker();
      if (path) {
        setRoot(path);
      }
    } catch (e) {
      onError(errorText(e));
    }
  }

  const rootValue = root ?? settings.rama_root;

  return (
    <section>
      <div className="form-row">
        <label htmlFor="root">Rama checkout folder</label>
        <input
          id="root"
          type="text"
          value={rootValue}
          placeholder="/path/to/rama"
          onChange={(e) => setRoot(e.target.value)}
          style={{ minWidth: 320 }}
        />
        <button onClick={browseFolder}>Browse…</button>
        <button onClick={() => save({ rama_root: rootValue.trim() }).then(() => setRoot(null))}>Save</button>
      </div>

      <div className="form-row">
        <label htmlFor="theme">Theme</label>
        <select id="theme" value={settings.theme} onChange={(e) => save({ theme: e.target.value as Settings["theme"] })}>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
      </div>

      <div className="form-row">
        <label htmlFor="interval">Refresh every (seconds)</label>
        <input
          id="interval"
          type="text"
          key={settings.probe_interval_s}
          defaultValue={settings.probe_interval_s}
          onBlur={(e) => save({ probe_interval_s: Number(e.target.value) })}
          style={{ width: 80 }}
        />
      </div>

      <div className="form-row">
        <label htmlFor="quit">When Launchpad quits</label>
        <select
          id="quit"
          value={settings.quit_behavior}
          onChange={(e) => save({ quit_behavior: e.target.value as Settings["quit_behavior"] })}
        >
          <option value="leave_running">Leave apps running</option>
          <option value="ask">Ask</option>
          <option value="stop_all">Stop all apps</option>
        </select>
      </div>

      <div className="form-row">
        <label htmlFor="allow-ext">Allow stopping external processes</label>
        <input
          id="allow-ext"
          type="checkbox"
          checked={settings.allow_external_stop}
          onChange={(e) => save({ allow_external_stop: e.target.checked })}
        />
      </div>

      <div className="form-row">
        <label htmlFor="confirm-ext">Confirm before stopping external processes</label>
        <input
          id="confirm-ext"
          type="checkbox"
          checked={settings.confirm_external_stop}
          onChange={(e) => save({ confirm_external_stop: e.target.checked })}
        />
      </div>

      <div className="form-row">
        <label>Doctor</label>
        <button onClick={runDoctor}>Run doctor</button>
      </div>
      {report && (
        <div className="doctor">
          <dl>
            {report.globals.map(([label, value]) => (
              <div key={label} style={{ display: "contents" }}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          <table>
            <thead>
              <tr><th>Card</th><th>Runs</th><th>Port</th><th>Status</th></tr>
            </thead>
            <tbody>
              {report.rows.map((row) => (
                <tr key={row.key}>
                  <td>{row.name}</td>
                  <td>
                    {row.executable ?? "(none)"}
                    {row.interpreter_from ? ` (${row.interpreter_from})` : ""}
                  </td>
                  <td>{row.port === null ? "" : `${row.port}: ${row.port_state}`}</td>
                  <td>{row.problem ?? "ok"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="form-row">
        <label>Telemetry</label>
        <span className="muted">Off. Launchpad sends no data (decision 5).</span>
      </div>
    </section>
  );
}
