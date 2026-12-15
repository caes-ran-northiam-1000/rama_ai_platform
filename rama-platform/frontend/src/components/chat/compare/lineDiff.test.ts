import { describe, expect, it } from "vitest";
import { diffStats, lineDiff, MAX_DIFF_CELLS, type DiffOp } from "./lineDiff";
import { compareKind } from "./CompareView";

/** Rebuilds the "before" and "after" texts from the ops, to check the diff is faithful. */
function replay(ops: DiffOp[]) {
  const before = ops.filter((o) => o.type !== "add").map((o) => o.text);
  const after = ops.filter((o) => o.type !== "remove").map((o) => o.text);
  return { before, after };
}

describe("lineDiff", () => {
  it("reports identical inputs as all-same", () => {
    const ops = lineDiff(["a", "b"], ["a", "b"])!;
    expect(ops.every((o) => o.type === "same")).toBe(true);
    expect(diffStats(ops)).toEqual({ added: 0, removed: 0 });
  });

  it("finds an insertion and a deletion", () => {
    const a = ["one", "two", "three"];
    const b = ["one", "two-and-a-half", "three"];
    const ops = lineDiff(a, b)!;
    expect(diffStats(ops)).toEqual({ added: 1, removed: 1 });
    expect(ops).toContainEqual({ type: "remove", text: "two" });
    expect(ops).toContainEqual({ type: "add", text: "two-and-a-half" });
  });

  it("is faithful: replaying the ops reproduces both inputs exactly", () => {
    const a = ["x", "y", "z", "", "end"];
    const b = ["y", "new", "z", "end", "tail"];
    const { before, after } = replay(lineDiff(a, b)!);
    expect(before).toEqual(a);
    expect(after).toEqual(b);
  });

  it("handles empty inputs", () => {
    expect(lineDiff([], [])).toEqual([]);
    expect(diffStats(lineDiff([], ["a"])!)).toEqual({ added: 1, removed: 0 });
    expect(diffStats(lineDiff(["a"], [])!)).toEqual({ added: 0, removed: 1 });
  });

  it("declines inputs too large for the table, instead of freezing", () => {
    const side = Math.ceil(Math.sqrt(MAX_DIFF_CELLS)) + 1;
    const big = Array.from({ length: side }, (_, i) => `line ${i}`);
    expect(lineDiff(big, big)).toBeNull();
  });
});

describe("compareKind", () => {
  it.each([
    ["image/png", "image"],
    ["text/markdown", "text"],
    ["application/json", "text"],
    ["video/mp4", "unsupported"],
    ["application/pdf", "unsupported"],
  ])("classifies %s as %s", (type, kind) => {
    expect(compareKind(type)).toBe(kind);
  });
});
