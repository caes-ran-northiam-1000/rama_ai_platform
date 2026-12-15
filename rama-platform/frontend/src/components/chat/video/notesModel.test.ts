import { describe, expect, it } from "vitest";
import { notesReducer, parseLegacyNotes, planMigration, sortNotes, type VideoNote } from "./notesModel";

const note = (id: string, timestamp: number, text = id): VideoNote => ({ id, timestamp, text });

describe("parseLegacyNotes", () => {
  it("reads valid notes and drops the rest", () => {
    const raw = JSON.stringify([
      { id: "a", timestamp: 3, text: "keep" },
      { id: "", timestamp: 1, text: "no id" },
      { id: "b", timestamp: -1, text: "negative" },
      { id: "c", timestamp: 2, text: "   " },
      "junk",
    ]);
    expect(parseLegacyNotes(raw)).toEqual([{ id: "a", timestamp: 3, text: "keep" }]);
  });

  it("returns nothing for missing, corrupt, or non-array values", () => {
    expect(parseLegacyNotes(null)).toEqual([]);
    expect(parseLegacyNotes("{not json")).toEqual([]);
    expect(parseLegacyNotes('{"a":1}')).toEqual([]);
  });
});

describe("planMigration", () => {
  it("imports only the notes the server does not already have", () => {
    const legacy = [note("l1", 5, "first"), note("l2", 9, "second")];
    const onServer = [note("s1", 5, "first")];
    expect(planMigration(legacy, onServer).map((n) => n.text)).toEqual(["second"]);
  });

  it("is idempotent: a second run after a full import imports nothing", () => {
    const legacy = [note("l1", 5, "first")];
    const afterImport = [note("s1", 5, "first")];
    expect(planMigration(legacy, afterImport)).toEqual([]);
  });
});

describe("notesReducer", () => {
  it("keeps notes sorted by timestamp", () => {
    const notes = notesReducer([note("b", 20)], { type: "loaded", notes: [note("a", 10)] });
    expect(notes.map((n) => n.id)).toEqual(["a"]);
    const added = notesReducer(notes, { type: "add_pending", tempId: "t", timestamp: 5, text: "early" });
    expect(added.map((n) => n.id)).toEqual(["t", "a"]);
  });

  it("swaps a pending note for the saved one", () => {
    let notes = notesReducer([], { type: "add_pending", tempId: "t", timestamp: 1, text: "x" });
    expect(notes[0]!.pending).toBe(true);
    notes = notesReducer(notes, { type: "add_saved", tempId: "t", note: note("srv", 1, "x") });
    expect(notes).toEqual([note("srv", 1, "x")]);
  });

  it("rolls back a failed add", () => {
    const notes = notesReducer([], { type: "add_pending", tempId: "t", timestamp: 1, text: "x" });
    expect(notesReducer(notes, { type: "add_failed", tempId: "t" })).toEqual([]);
  });

  it("restores a note whose removal failed, without duplicating it", () => {
    const original = note("a", 2);
    const after = notesReducer([original], { type: "remove_pending", id: "a" });
    expect(after).toEqual([]);
    expect(notesReducer(after, { type: "remove_failed", note: original })).toEqual([original]);
    expect(notesReducer([original], { type: "remove_failed", note: original })).toEqual([original]);
  });

  it("appends an imported note once", () => {
    const first = notesReducer([], { type: "append", note: note("x", 1) });
    expect(notesReducer(first, { type: "append", note: note("x", 1) })).toHaveLength(1);
  });

  it("sortNotes does not mutate its input", () => {
    const input = [note("b", 2), note("a", 1)];
    sortNotes(input);
    expect(input[0]!.id).toBe("b");
  });
});
