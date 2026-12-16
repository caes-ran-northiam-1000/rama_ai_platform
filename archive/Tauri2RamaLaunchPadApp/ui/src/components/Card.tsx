import type { MouseEvent as ReactMouseEvent } from "react";
import { api, errorText } from "../ipc/commands";
import type { AppView } from "../ipc/types";
import { canStart, canStop, isStopping, STATE_LABEL, uptime } from "../lib/format";

interface Props {
  view: AppView;
  errors: string[];
  recordError: (key: string, message: string) => void;
  clearErrors: (key: string) => void;
  onOpen: () => void;
}

export default function Card({ view, errors, recordError, clearErrors, onOpen }: Props) {
  const { spec, status } = view;

  async function act(e: ReactMouseEvent, verb: "start" | "stop") {
    e.stopPropagation();
    try {
      if (verb === "start") {
        await api.startApp(spec.key);
        clearErrors(spec.key);
      } else {
        await api.stopApp(spec.key);
      }
    } catch (err) {
      recordError(spec.key, errorText(err));
    }
  }

  return (
    <div
      className="card"
      role="button"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(e) => e.key === "Enter" && onOpen()}
    >
      <div className="card-head">
        <span className="glyph" aria-hidden>{spec.glyph}</span>
        <span className="card-name">{spec.name}</span>
        <span className={`badge ${status.state}`}>{STATE_LABEL[status.state]}</span>
      </div>
      <p className="card-desc">{spec.desc}</p>
      {isStopping(view) && (
        <p className="muted" style={{ margin: 0 }}>Stopping. If it does not exit, it will be force-stopped after the grace period.</p>
      )}
      {status.problem && <p className="muted" style={{ margin: 0 }}>{status.problem}</p>}
      {errors.length > 0 && (
        <ul className="errors" aria-label={`Recent errors for ${spec.name}`}>
          {errors.map((message, i) => (
            <li key={i}>{message}</li>
          ))}
        </ul>
      )}
      <div className="card-foot">
        {status.probe_ms !== null && <span>{status.probe_ms} ms</span>}
        {status.uptime_s !== null && <span>up {uptime(status.uptime_s)}</span>}
        <span style={{ flex: 1 }} />
        {canStart(view) && (
          <button className="primary" onClick={(e) => act(e, "start")}>Start</button>
        )}
        {canStop(view) && (
          <button onClick={(e) => act(e, "stop")}>Stop</button>
        )}
        {isStopping(view) && <button disabled>Stopping…</button>}
      </div>
    </div>
  );
}
