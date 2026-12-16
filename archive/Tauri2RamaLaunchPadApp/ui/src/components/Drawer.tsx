import { useEffect, useState } from "react";
import { api, errorText } from "../ipc/commands";
import type { AppView, Settings } from "../ipc/types";
import { canStart, canStop, isStopping, STATE_LABEL, uptime } from "../lib/format";

interface Props {
  view: AppView;
  settings: Settings | null;
  errors: string[];
  recordError: (key: string, message: string) => void;
  clearErrors: (key: string) => void;
  onClose: () => void;
}

/** Details, redacted log tail, and actions. External stops need a second click. */
export default function Drawer({ view, settings, errors, recordError, clearErrors, onClose }: Props) {
  const { spec, status } = view;
  const [log, setLog] = useState("");
  const [armed, setArmed] = useState(false);
  const [height, setHeight] = useState(70); // percentage of viewport height
  const [isResizing, setIsResizing] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () =>
      api.tailLog(spec.key).then((text) => alive && setLog(text)).catch((e) => alive && setLog(errorText(e)));
    load();
    const id = window.setInterval(load, 2000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [spec.key]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    if (!isResizing) return;

    const handleMove = (e: MouseEvent | TouchEvent) => {
      const clientY = 'touches' in e ? e.touches[0].clientY : e.clientY;
      const newHeight = ((window.innerHeight - clientY) / window.innerHeight) * 100;
      setHeight(Math.max(20, Math.min(95, newHeight)));
    };

    const handleEnd = () => setIsResizing(false);

    window.addEventListener('mousemove', handleMove);
    window.addEventListener('touchmove', handleMove);
    window.addEventListener('mouseup', handleEnd);
    window.addEventListener('touchend', handleEnd);

    return () => {
      window.removeEventListener('mousemove', handleMove);
      window.removeEventListener('touchmove', handleMove);
      window.removeEventListener('mouseup', handleEnd);
      window.removeEventListener('touchend', handleEnd);
    };
  }, [isResizing]);

  async function stopExternal() {
    if (settings?.confirm_external_stop && !armed) {
      setArmed(true);
      return;
    }
    try {
      await api.stopApp(spec.key, true, true);
    } catch (e) {
      recordError(spec.key, errorText(e));
    }
    setArmed(false);
  }

  async function run(verb: "start" | "stop") {
    try {
      if (verb === "start") {
        await api.startApp(spec.key);
        clearErrors(spec.key);
      } else {
        await api.stopApp(spec.key);
      }
    } catch (e) {
      recordError(spec.key, errorText(e));
    }
  }

  return (
    <div className="scrim" onClick={onClose}>
      <aside
        className="drawer"
        role="dialog"
        aria-label={spec.name}
        style={{ height: `${height}vh` }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="resize-handle"
          onMouseDown={() => setIsResizing(true)}
          onTouchStart={() => setIsResizing(true)}
        />
        <h2 style={{ marginTop: 0 }}>
          <span aria-hidden>{spec.glyph}</span> {spec.name}
        </h2>
        <p className="muted">{spec.desc}</p>
        <dl>
          <dt>State</dt><dd>{STATE_LABEL[status.state]}{status.uptime_s !== null ? ` · up ${uptime(status.uptime_s)}` : ""}</dd>
          {status.problem && (<><dt>Problem</dt><dd>{status.problem}</dd></>)}
          {status.pid !== null && (<><dt>PID</dt><dd>{status.pid}</dd></>)}
          {status.external_pids.length > 0 && (<><dt>External PIDs</dt><dd>{status.external_pids.join(", ")}</dd></>)}
          {status.probe_ms !== null && (<><dt>Probe</dt><dd>{spec.probe} · {status.probe_ms} ms</dd></>)}
          <dt>Kind</dt><dd>{spec.kind}</dd>
          <dt>Section</dt><dd>{spec.section}</dd>
          {spec.cwd && (<><dt>Folder</dt><dd>{spec.cwd}</dd></>)}
          {spec.cmd.length > 0 && (<><dt>Command</dt><dd>{spec.cmd.join(" ")}</dd></>)}
          {spec.url && (<><dt>URL</dt><dd>{spec.url}</dd></>)}
          {spec.depends_on.length > 0 && (<><dt>Depends on</dt><dd>{spec.depends_on.join(", ")}</dd></>)}
        </dl>

        <div className="row">
          {canStart(view) && <button className="primary" onClick={() => run("start")}>Start</button>}
          {canStop(view) && <button onClick={() => run("stop")}>Stop</button>}
          {status.external_pids.length > 0 && spec.stop && (spec.external_stop || settings?.allow_external_stop) && (
            <button className="danger" onClick={stopExternal}>
              {armed ? "Confirm: stop external process" : "Stop external process"}
            </button>
          )}
        </div>

        {isStopping(view) && (
          <p className="muted">Stopping. A force-stop follows if the process does not exit within the grace period.</p>
        )}

        <h3>Recent errors</h3>
        {errors.length === 0 ? (
          <p className="muted">None. Errors stay here until the next successful start.</p>
        ) : (
          <ul className="errors">
            {errors.map((message, i) => (
              <li key={i}>{message}</li>
            ))}
          </ul>
        )}

        <h3>Log</h3>
        <pre className="log">{log || "No log yet."}</pre>
      </aside>
    </div>
  );
}
