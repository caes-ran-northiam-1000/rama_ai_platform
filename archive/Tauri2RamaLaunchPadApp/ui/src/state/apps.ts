import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { api, errorText } from "../ipc/commands";
import type { Snapshot } from "../ipc/types";

/** Latest snapshot. The backend ticker pushes a "snapshot" event every probe interval. */
export function useSnapshot() {
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | undefined;
    api
      .getSnapshot()
      .then((s) => alive && setSnap(s))
      .catch((e) => alive && setError(errorText(e)));
    listen<Snapshot>("snapshot", (event) => alive && setSnap(event.payload)).then((off) => {
      if (alive) unlisten = off;
      else off();
    });
    return () => {
      alive = false;
      unlisten?.();
    };
  }, []);

  return { snap, error };
}
