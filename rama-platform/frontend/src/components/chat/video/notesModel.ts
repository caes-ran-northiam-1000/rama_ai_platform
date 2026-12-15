import { z } from "zod";

/** A timestamped note on a video attachment. `pending` marks an optimistic add not yet saved. */
export interface VideoNote {
  id: string;
  timestamp: number;
  text: string;
  pending?: boolean;
}

export const NOTE_MAX_LENGTH = 1000;

const legacyNoteSchema = z.object({
  id: z.string().min(1),
  timestamp: z.number().finite().nonnegative(),
  text: z.string().trim().min(1).max(NOTE_MAX_LENGTH),
});

/**
 * Notes saved by the earlier version in this browser's localStorage. Anything that doesn't
 * match the schema is dropped, so a corrupted value can't break the panel.
 */
export function parseLegacyNotes(raw: string | null): VideoNote[] {
  if (!raw) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];
  return parsed.flatMap((item) => {
    const result = legacyNoteSchema.safeParse(item);
    return result.success ? [result.data] : [];
  });
}

/** Legacy notes that the server doesn't have yet. Matching is by time and text, so a retry never duplicates. */
export function planMigration(legacy: readonly VideoNote[], onServer: readonly VideoNote[]): VideoNote[] {
  const key = (note: VideoNote) => `${note.timestamp.toFixed(3)}|${note.text}`;
  const existing = new Set(onServer.map(key));
  return legacy.filter((note) => !existing.has(key(note)));
}

export type NotesAction =
  | { type: "loaded"; notes: VideoNote[] }
  | { type: "add_pending"; tempId: string; timestamp: number; text: string }
  | { type: "add_saved"; tempId: string; note: VideoNote }
  | { type: "append"; note: VideoNote }
  | { type: "add_failed"; tempId: string }
  | { type: "remove_pending"; id: string }
  | { type: "remove_failed"; note: VideoNote };

/** Keeps notes in time order, the order a reviewer scans them in. */
export function sortNotes(notes: readonly VideoNote[]): VideoNote[] {
  return [...notes].sort((a, b) => a.timestamp - b.timestamp || a.id.localeCompare(b.id));
}

export function notesReducer(notes: VideoNote[], action: NotesAction): VideoNote[] {
  switch (action.type) {
    case "loaded":
      return sortNotes(action.notes);
    case "add_pending":
      return sortNotes([...notes, { id: action.tempId, timestamp: action.timestamp, text: action.text, pending: true }]);
    case "add_saved":
      return sortNotes(notes.map((n) => (n.id === action.tempId ? action.note : n)));
    case "append":
      return notes.some((n) => n.id === action.note.id) ? notes : sortNotes([...notes, action.note]);
    case "add_failed":
      return notes.filter((n) => n.id !== action.tempId);
    case "remove_pending":
      return notes.filter((n) => n.id !== action.id);
    case "remove_failed":
      // Restore the note only if it isn't already back (for example after a refresh)
      return notes.some((n) => n.id === action.note.id) ? notes : sortNotes([...notes, action.note]);
  }
}
