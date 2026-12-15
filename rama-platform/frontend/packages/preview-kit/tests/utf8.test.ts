// @vitest-environment node
import { describe, expect, it } from "vitest";
import { utf8SafeEnd } from "../src/utils/utf8";

const encoder = new TextEncoder();

describe("utf8SafeEnd", () => {
  // Mixed one-, two-, three-, and four-byte characters
  const text = "aé€𝄞b";
  const bytes = encoder.encode(text);

  it("never produces a cut that ends inside a character, at any offset", () => {
    for (let max = 0; max <= bytes.length; max++) {
      const end = utf8SafeEnd(bytes, max);
      expect(end).toBeLessThanOrEqual(max);
      // Decoding the kept bytes strictly must not throw, so no partial sequence remains
      expect(() => new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(0, end))).not.toThrow();
    }
  });

  it("keeps a character that ends exactly at the cut", () => {
    // "é" is two bytes: C3 A9. A cut at 2 keeps the whole character.
    expect(utf8SafeEnd(encoder.encode("é"), 2)).toBe(2);
  });

  it("drops a character that the cut splits", () => {
    expect(utf8SafeEnd(encoder.encode("é"), 1)).toBe(0);
    expect(utf8SafeEnd(encoder.encode("a€"), 2)).toBe(1);
  });

  it("returns the full length when the cut is past the end", () => {
    expect(utf8SafeEnd(bytes, bytes.length + 10)).toBe(bytes.length);
  });
});
