import { useMemo, useState } from "react";
import { api, errorText } from "../ipc/commands";
import type { AppView, Settings, Snapshot } from "../ipc/types";
import Card from "../components/Card";
import Drawer from "../components/Drawer";

interface Props {
  snap: Snapshot;
  settings: Settings | null;
  errors: Record<string, string[]>;
  recordError: (key: string, message: string) => void;
  clearErrors: (key: string) => void;
  onMessage: (text: string) => void;
}

/** Core stack strip, search, and the section-grouped card grid. */
export default function AppsView({ snap, settings, errors, recordError, clearErrors, onMessage }: Props) {
  const [query, setQuery] = useState("");
  const [section, setSection] = useState("All");
  const [openKey, setOpenKey] = useState<string | null>(null);

  const sections = useMemo(() => ["All", ...new Set(snap.apps.map((a) => a.spec.section))], [snap.apps]);

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const visible = snap.apps.filter((v) => {
      if (section !== "All" && v.spec.section !== section) return false;
      if (!q) return true;
      return `${v.spec.name} ${v.spec.key} ${v.spec.desc}`.toLowerCase().includes(q);
    });
    const map = new Map<string, AppView[]>();
    for (const v of visible) {
      map.set(v.spec.section, [...(map.get(v.spec.section) ?? []), v]);
    }
    return [...map.entries()];
  }, [snap.apps, query, section]);

  const open = snap.apps.find((v) => v.spec.key === openKey) ?? null;

  async function runCore(action: "start" | "stop") {
    try {
      if (action === "start") {
        await api.startCore();
        onMessage("Starting the core stack…");
      } else {
        onMessage((await api.stopCore()).join(" · "));
      }
    } catch (e) {
      onMessage(errorText(e));
    }
  }

  return (
    <>
      <div className="stack">
        <strong>Core stack</strong>
        <span className="muted">daemon → vision → backend → web app</span>
        <span style={{ flex: 1 }} />
        <button className="primary" disabled={!snap.root_set} onClick={() => runCore("start")}>
          Start core
        </button>
        <button onClick={() => runCore("stop")}>Stop core</button>
      </div>
      {!snap.root_set && (
        <div className="warning">Set your Rama checkout in Settings before starting apps.</div>
      )}

      <div className="toolbar">
        <input
          type="text"
          placeholder="Search apps"
          aria-label="Search apps"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select aria-label="Section" value={section} onChange={(e) => setSection(e.target.value)}>
          {sections.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </div>

      {groups.map(([name, items]) => (
        <section key={name}>
          <div className="section-title">{name}</div>
          <div className="grid">
            {items.map((v) => (
              <Card
                key={v.spec.key}
                view={v}
                errors={errors[v.spec.key] ?? []}
                recordError={recordError}
                clearErrors={clearErrors}
                onOpen={() => setOpenKey(v.spec.key)}
              />
            ))}
          </div>
        </section>
      ))}
      {groups.length === 0 && <p className="muted">No apps match.</p>}

      {open && (
        <Drawer
          view={open}
          settings={settings}
          errors={errors[open.spec.key] ?? []}
          recordError={recordError}
          clearErrors={clearErrors}
          onClose={() => setOpenKey(null)}
        />
      )}
    </>
  );
}
