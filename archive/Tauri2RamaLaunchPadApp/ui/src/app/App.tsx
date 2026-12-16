import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { api, errorText } from "../ipc/commands";
import type { CoreLog, Settings } from "../ipc/types";
import { useSnapshot } from "../state/apps";
import AppsView from "../views/AppsView";
import SettingsView from "../views/SettingsView";

type Page = "apps" | "settings";
type Errors = Record<string, string[]>;

/** Keep this many recent failures per app; cleared by the next successful start. */
const MAX_ERRORS = 3;

export default function App() {
  const { snap, error } = useSnapshot();
  const [page, setPage] = useState<Page>("apps");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [errors, setErrors] = useState<Errors>({});

  const recordError = (key: string, message: string) =>
    setErrors((prev) => ({ ...prev, [key]: [message, ...(prev[key] ?? [])].slice(0, MAX_ERRORS) }));

  const clearErrors = (key: string) =>
    setErrors((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });

  useEffect(() => {
    api.getSettings().then(setSettings).catch((e) => setToast(errorText(e)));
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = settings?.theme ?? "light";
  }, [settings?.theme]);

  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 3500);
    return () => window.clearTimeout(id);
  }, [toast]);

  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | undefined;
    listen<CoreLog>("core-log", (event) => {
      if (!alive) return;
      const { key, ok, message } = event.payload;
      if (ok) {
        setToast(`${key}: ${message}`);
      } else {
        recordError(key, message);
      }
    }).then((off) => {
      if (alive) unlisten = off;
      else off();
    });
    return () => {
      alive = false;
      unlisten?.();
    };
  }, []);

  const running = snap?.apps.filter((a) => a.status.state === "running").length ?? 0;
  const total = snap?.apps.length ?? 0;

  return (
    <div className="shell">
      <header className="header">
        <h1>Rama Launchpad</h1>
        <span className="muted">
          {snap ? `${running} of ${total} running` : error ? "Cannot reach the core" : "Loading…"}
        </span>
      </header>

      <nav className="nav" aria-label="Pages">
        <button aria-current={page === "apps" ? "page" : undefined} onClick={() => setPage("apps")}>
          Apps
        </button>
        <button aria-current={page === "settings" ? "page" : undefined} onClick={() => setPage("settings")}>
          Settings
        </button>
      </nav>

      {snap && snap.warnings.length > 0 && (
        <div className="warning" role="status">
          {snap.warnings.length} registry or settings warning(s): {snap.warnings[0]}
        </div>
      )}
      {error && <div className="warning">{error}</div>}

      {page === "apps" && snap && (
        <AppsView
          snap={snap}
          settings={settings}
          errors={errors}
          recordError={recordError}
          clearErrors={clearErrors}
          onMessage={setToast}
        />
      )}
      {page === "settings" && (
        <SettingsView
          settings={settings}
          onSaved={(next) => {
            setSettings(next);
            setToast("Settings saved");
          }}
          onError={setToast}
        />
      )}

      {toast && <div className="toast" role="status">{toast}</div>}
    </div>
  );
}
