import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { isAbortError } from "../../../lib/api/client";
import { notesReducer, parseLegacyNotes, planMigration, type VideoNote } from "./notesModel";
import { videoNotesApi, type VideoNotesApi } from "./videoNotesApi";

const LEGACY_KEY = (attachmentId: string) => `rama.video-notes.${attachmentId}`;

export type NotesStatus = "loading" | "ready" | "error";

export interface VideoNotesHandle {
  notes: VideoNote[];
  status: NotesStatus;
  error: string | null;
  notice: string | null;
  add: (timestamp: number, text: string) => Promise<void>;
  remove: (id: string) => Promise<void>;
}

/**
 * Notes for one attachment, kept on the server so they follow the person across devices.
 *
 * Adds and removes show immediately and roll back if the server refuses them. Notes saved by
 * the earlier browser-only version are imported once, and only removed from this browser after
 * every one has been saved, so a partial failure can be retried without losing anything.
 */
export function useVideoNotes(attachmentId: string | undefined, api: VideoNotesApi = videoNotesApi): VideoNotesHandle {
  const [notes, dispatch] = useReducer(notesReducer, []);
  const [status, setStatus] = useState<NotesStatus>("loading");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const attachmentRef = useRef(attachmentId);
  attachmentRef.current = attachmentId;

  useEffect(() => {
    if (!attachmentId) return;
    const controller = new AbortController();
    setStatus("loading");
    setError(null);
    setNotice(null);
    // Clear the previous attachment's notes so they can't show under the new one
    dispatch({ type: "loaded", notes: [] });

    void (async () => {
      try {
        const serverNotes = await api.list(attachmentId, controller.signal);
        dispatch({ type: "loaded", notes: serverNotes });
        setStatus("ready");

        // Migration is isolated: a failed import never hides notes that loaded fine
        const legacy = readLegacy(attachmentId);
        const toImport = planMigration(legacy, serverNotes);
        if (toImport.length === 0) {
          if (legacy.length > 0) clearLegacy(attachmentId);
          return;
        }
        let imported = 0;
        try {
          for (const note of toImport) {
            if (controller.signal.aborted) return;
            const saved = await api.create(attachmentId, note.timestamp, note.text);
            dispatch({ type: "append", note: saved });
            imported++;
          }
          clearLegacy(attachmentId);
          setNotice(`Imported ${imported} ${imported === 1 ? "note" : "notes"} saved in this browser.`);
        } catch (cause) {
          if (controller.signal.aborted) return;
          // The rest stay in this browser, so the next visit retries them
          setNotice(
            `${toImport.length - imported} ${toImport.length - imported === 1 ? "note" : "notes"} saved in this browser could not be imported yet. ${
              cause instanceof Error ? cause.message : ""
            }`.trim(),
          );
        }
      } catch (cause) {
        if (isAbortError(cause) || controller.signal.aborted) return;
        setStatus("error");
        setError(cause instanceof Error ? cause.message : "Notes could not be loaded.");
      }
    })();

    return () => controller.abort();
  }, [attachmentId, api]);

  const add = useCallback(
    async (timestamp: number, text: string) => {
      const trimmed = text.trim();
      const owner = attachmentId;
      if (!owner || !trimmed) return;
      const tempId = `pending-${Math.random().toString(36).slice(2)}`;
      dispatch({ type: "add_pending", tempId, timestamp, text: trimmed });
      try {
        const saved = await api.create(owner, timestamp, trimmed);
        if (attachmentRef.current !== owner) return;
        dispatch({ type: "add_saved", tempId, note: saved });
      } catch (cause) {
        if (attachmentRef.current !== owner) return;
        dispatch({ type: "add_failed", tempId });
        setError(cause instanceof Error ? cause.message : "The note could not be saved.");
      }
    },
    [attachmentId, api],
  );

  const remove = useCallback(
    async (id: string) => {
      const owner = attachmentId;
      if (!owner) return;
      const previous = notes.find((n) => n.id === id);
      dispatch({ type: "remove_pending", id });
      try {
        await api.remove(owner, id);
      } catch (cause) {
        if (attachmentRef.current !== owner) return;
        if (previous) dispatch({ type: "remove_failed", note: previous });
        setError(cause instanceof Error ? cause.message : "The note could not be removed.");
      }
    },
    [attachmentId, api, notes],
  );

  return { notes, status, error, notice, add, remove };
}

function readLegacy(attachmentId: string): VideoNote[] {
  try {
    return parseLegacyNotes(globalThis.localStorage?.getItem(LEGACY_KEY(attachmentId)) ?? null);
  } catch {
    return [];
  }
}

function clearLegacy(attachmentId: string): void {
  try {
    globalThis.localStorage?.removeItem(LEGACY_KEY(attachmentId));
  } catch {
    // Storage may be unavailable; the notes are already saved on the server
  }
}
