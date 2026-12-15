// @vitest-environment node
import { describe, expect, it } from "vitest";
import { readSourceText } from "../src/handlers/shared/readSource";

describe("readSourceText", () => {
  it("reads small files whole", async () => {
    const result = await readSourceText({ kind: "blob", blob: new Blob(["héllo"]), name: "a.txt" }, 1024);
    expect(result).toEqual({ text: "héllo", truncated: false, size: 6 });
  });

  it("truncates at a character boundary so no replacement glyph ends the text", async () => {
    // Each "€" is three bytes, so a plain byte cut would often split one
    const text = "€".repeat(100);
    for (let cap = 1; cap < 60; cap++) {
      const result = await readSourceText({ kind: "blob", blob: new Blob([text]), name: "a.txt" }, cap);
      expect(result.truncated).toBe(true);
      expect(result.text).not.toContain("\uFFFD");
      expect(new TextEncoder().encode(result.text).length).toBeLessThanOrEqual(cap);
    }
  });
});
