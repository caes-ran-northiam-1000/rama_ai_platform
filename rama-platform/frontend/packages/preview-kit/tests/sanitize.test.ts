// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { sanitizeHtml } from "../src/handlers/shared/sanitize";

describe("sanitizeHtml", () => {
  it("removes scripts and inline event handlers", () => {
    const out = sanitizeHtml('<p onclick="x()">hi</p><script>alert(1)</script>');
    expect(out).not.toContain("<script");
    expect(out).not.toContain("onclick");
    expect(out).toContain("hi");
  });

  it("removes forms, frames, and embedded objects", () => {
    const out = sanitizeHtml('<form action="/x"><input></form><iframe src="https://evil.test"></iframe><object data="x"></object>');
    expect(out).not.toMatch(/<(form|iframe|object)/);
  });

  it("drops remote images but keeps data URIs", () => {
    const out = sanitizeHtml('<img src="https://tracker.test/p.gif" alt="pixel"><img src="data:image/png;base64,AAAA" alt="ok">');
    expect(out).not.toContain("tracker.test");
    expect(out).toContain("data:image/png");
  });

  it("forces links to open without opener access", () => {
    const out = sanitizeHtml('<a href="https://example.test">x</a>');
    expect(out).toContain('target="_blank"');
    expect(out).toContain('rel="noopener noreferrer"');
  });

  it("keeps a style block from <head>, where document CSS usually lives", () => {
    const doc = "<!doctype html><html><head><style>p{color:red}</style></head><body><p>x</p></body></html>";
    expect(sanitizeHtml(doc, { keepStyles: true })).toContain("p{color:red}");
    expect(sanitizeHtml(doc)).not.toContain("p{color:red}");
  });

  it("keeps style blocks only when asked", () => {
    expect(sanitizeHtml("<style>p{color:red}</style><p>x</p>")).not.toContain("<style");
    expect(sanitizeHtml("<style>p{color:red}</style><p>x</p>", { keepStyles: true })).toContain("<style");
  });
});
