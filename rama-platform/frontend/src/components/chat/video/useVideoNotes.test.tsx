import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useVideoNotes } from "./useVideoNotes";
import type { VideoNote } from "./notesModel";
import type { VideoNotesApi } from "./videoNotesApi";

const LEGACY = (id: string) => `rama.video-notes.${id}`;
const legacyStorage = new Map<string, string>();
const localStorageMock = {
  clear: () => legacyStorage.clear(),
  getItem: (key: string) => legacyStorage.get(key) ?? null,
  removeItem: (key: string) => { legacyStorage.delete(key); },
  setItem: (key: string, value: string) => { legacyStorage.set(key, value); },
};

function memoryApi(initial: VideoNote[] = []) {
  const store = [...initial];
  let counter = 0;
  const api: VideoNotesApi = {
    list: vi.fn(async () => [...store]),
    create: vi.fn(async (_id: string, timestamp: number, text: string) => {
      const note = { id: `srv-${++counter}`, timestamp, text };
      store.push(note);
      return note;
    }),
    remove: vi.fn(async (_id: string, noteId: string) => {
      const index = store.findIndex((n) => n.id === noteId);
      if (index >= 0) store.splice(index, 1);
    }),
  };
  return { api, store };
}

beforeEach(() => {
  vi.stubGlobal("localStorage", localStorageMock);
  localStorageMock.clear();
});

describe("useVideoNotes", () => {
  it("imports browser-saved notes once, then clears them from this browser", async () => {
    localStorage.setItem(LEGACY("clip"), JSON.stringify([{ id: "old", timestamp: 4, text: "from before" }]));
    const { api, store } = memoryApi();
    const { result } = renderHook(() => useVideoNotes("clip", api));

    await waitFor(() => expect(result.current.notice).toMatch(/Imported 1 note/));
    expect(store.map((n) => n.text)).toEqual(["from before"]);
    expect(localStorage.getItem(LEGACY("clip"))).toBeNull();
  });

  it("keeps the browser copy when an import fails, so a retry loses nothing", async () => {
    localStorage.setItem(LEGACY("clip"), JSON.stringify([{ id: "old", timestamp: 4, text: "keep me" }]));
    const { api } = memoryApi();
    api.create = vi.fn().mockRejectedValue(new Error("server busy"));
    const { result } = renderHook(() => useVideoNotes("clip", api));

    await waitFor(() => expect(result.current.notice).toMatch(/could not be imported yet/));
    expect(result.current.status).toBe("ready");
    expect(localStorage.getItem(LEGACY("clip"))).not.toBeNull();
  });

  it("shows a server note immediately and replaces the placeholder once saved", async () => {
    const { api } = memoryApi();
    const { result } = renderHook(() => useVideoNotes("clip", api));
    await waitFor(() => expect(result.current.status).toBe("ready"));

    await act(async () => { await result.current.add(12, "  moment  "); });
    expect(result.current.notes).toEqual([{ id: "srv-1", timestamp: 12, text: "moment" }]);
    expect(api.create).toHaveBeenCalledWith("clip", 12, "moment");
  });

  it("rolls back an add the server refuses, and reports why", async () => {
    const { api } = memoryApi();
    api.create = vi.fn().mockRejectedValue(new Error("Note limit reached"));
    const { result } = renderHook(() => useVideoNotes("clip", api));
    await waitFor(() => expect(result.current.status).toBe("ready"));

    await act(async () => { await result.current.add(1, "nope"); });
    expect(result.current.notes).toEqual([]);
    expect(result.current.error).toBe("Note limit reached");
  });

  it("restores a note whose removal the server refused", async () => {
    const existing = { id: "n1", timestamp: 3, text: "keep" };
    const { api } = memoryApi([existing]);
    api.remove = vi.fn().mockRejectedValue(new Error("forbidden"));
    const { result } = renderHook(() => useVideoNotes("clip", api));
    await waitFor(() => expect(result.current.notes).toHaveLength(1));

    await act(async () => { await result.current.remove("n1"); });
    expect(result.current.notes).toEqual([existing]);
    expect(result.current.error).toBe("forbidden");
  });

  it("clears notes when the attachment changes, and loads the new clip's notes only", async () => {
    const notesByClip: Record<string, VideoNote[]> = {
      "clip-a": [{ id: "a", timestamp: 1, text: "clip a note" }],
      "clip-b": [{ id: "b", timestamp: 2, text: "clip b note" }],
    };
    const api: VideoNotesApi = {
      list: vi.fn(async (id: string) => notesByClip[id] ?? []),
      create: vi.fn(),
      remove: vi.fn(),
    };
    const { result, rerender } = renderHook(({ id }) => useVideoNotes(id, api), {
      initialProps: { id: "clip-a" as string | undefined },
    });
    await waitFor(() => expect(result.current.notes.map((n) => n.id)).toEqual(["a"]));

    rerender({ id: "clip-b" });
    await waitFor(() => expect(result.current.notes.map((n) => n.id)).toEqual(["b"]));
  });
});
