// @vitest-environment node
import { describe, expect, it } from "vitest";
import { mergeHandlers, validatePlugin } from "../src/core/plugins";
import { BUILTIN_HANDLERS } from "../src/core/registry";
import type { PreviewHandler } from "../src/types/handler";

const load = () => Promise.resolve({ default: () => null as unknown as never });
const plugin = (overrides: Partial<PreviewHandler>): PreviewHandler => ({
  id: "acme-cad", label: "CAD", category: "model3d", extensions: ["acad"], load, ...overrides,
});

describe("handler plugins", () => {
  it("replaces a built-in that shares its id", () => {
    const merged = mergeHandlers(BUILTIN_HANDLERS, [plugin({ id: "pdf", label: "Custom PDF" })]);
    expect(merged.find((h) => h.id === "pdf")!.label).toBe("Custom PDF");
    expect(merged.filter((h) => h.id === "pdf")).toHaveLength(1);
  });

  it("rejects two plugins with the same id", () => {
    expect(() => mergeHandlers([], [plugin({}), plugin({})])).toThrow(/Duplicate preview plugin id/);
  });

  it("rejects uppercase or dotted extensions", () => {
    expect(() => validatePlugin(plugin({ extensions: ["PDF"] }))).toThrow(/lowercase/);
    expect(() => validatePlugin(plugin({ extensions: [".acad"] }))).toThrow(/leading dot/);
  });

  it("rejects a handler that has no way to match files", () => {
    expect(() => validatePlugin(plugin({ extensions: [] }))).toThrow(/needs extensions/);
  });
});
