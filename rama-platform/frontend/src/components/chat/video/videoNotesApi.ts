import { z } from "zod";
import { requestJson } from "../../../lib/api/client";
import type { VideoNote } from "./notesModel";

/**
 * Timestamped notes stored per user and per attachment on the server (new endpoints):
 *   GET    /api/chat/attachments/:id/notes            → { notes: [...] }
 *   POST   /api/chat/attachments/:id/notes            body { timestamp, text } → note
 *   DELETE /api/chat/attachments/:id/notes/:note_id   → 204
 */

const noteSchema = z.object({
  id: z.string().min(1),
  timestamp: z.number().finite().nonnegative(),
  text: z.string().min(1),
});

const listSchema = z.object({ notes: z.array(z.unknown()) });

function parseNote(value: unknown): VideoNote | null {
  const result = noteSchema.safeParse(value);
  return result.success ? result.data : null;
}

export interface VideoNotesApi {
  list(attachmentId: string, signal?: AbortSignal): Promise<VideoNote[]>;
  create(attachmentId: string, timestamp: number, text: string): Promise<VideoNote>;
  remove(attachmentId: string, noteId: string): Promise<void>;
}

const base = (attachmentId: string) => `/api/chat/attachments/${encodeURIComponent(attachmentId)}/notes`;

export const videoNotesApi: VideoNotesApi = {
  async list(attachmentId, signal) {
    const data = listSchema.parse(await requestJson<unknown>(base(attachmentId), { signal }));
    // Skip any malformed note rather than failing the whole list
    return data.notes.flatMap((item) => {
      const note = parseNote(item);
      return note ? [note] : [];
    });
  },

  async create(attachmentId, timestamp, text) {
    const data = await requestJson<unknown>(base(attachmentId), {
      method: "POST",
      body: { timestamp, text },
    });
    const note = parseNote(data);
    if (!note) throw new Error("The server returned an unrecognized note.");
    return note;
  },

  async remove(attachmentId, noteId) {
    await requestJson<void>(`${base(attachmentId)}/${encodeURIComponent(noteId)}`, { method: "DELETE" });
  },
};
