import { describe, expect, it } from "vitest";
import { clampWidth, INITIAL_PANEL_STATE, panelReducer } from "./panelState";
import type { MessageAttachment } from "../../../types";

const meta = (id: string): MessageAttachment => ({ id, name: `${id}.md`, media_type: "text/markdown", size: 10 });

describe("panelReducer", () => {
  it("opens an attachment in the loading state", () => {
    const next = panelReducer(INITIAL_PANEL_STATE, { type: "open", attachmentId: "a" });
    expect(next.attachmentId).toBe("a");
    expect(next.load.status).toBe("loading");
  });

  it("ignores a late result for an attachment that is no longer open", () => {
    let state = panelReducer(INITIAL_PANEL_STATE, { type: "open", attachmentId: "a" });
    state = panelReducer(state, { type: "open", attachmentId: "b" });
    const stale = panelReducer(state, { type: "loaded", attachmentId: "a", metadata: meta("a") });
    expect(stale).toBe(state);
    expect(stale.load.metadata).toBeNull();
  });

  it("records a current result and a current failure", () => {
    const opened = panelReducer(INITIAL_PANEL_STATE, { type: "open", attachmentId: "a" });
    const ok = panelReducer(opened, { type: "loaded", attachmentId: "a", metadata: meta("a") });
    expect(ok.load).toEqual({ status: "ready", metadata: meta("a"), error: null });
    const failed = panelReducer(opened, { type: "load_failed", attachmentId: "a", message: "gone" });
    expect(failed.load).toEqual({ status: "error", metadata: null, error: "gone" });
  });

  it("keeps size and fullscreen preference when switching attachments", () => {
    let state = panelReducer(INITIAL_PANEL_STATE, { type: "open", attachmentId: "a" });
    state = panelReducer(state, { type: "set_width", width: 480 });
    state = panelReducer(state, { type: "toggle_fullscreen" });
    state = panelReducer(state, { type: "open", attachmentId: "b" });
    expect(state.width).toBe(480);
    expect(state.fullscreen).toBe(true);
  });

  it("clears comparison when a new attachment opens", () => {
    let state = panelReducer(INITIAL_PANEL_STATE, { type: "open", attachmentId: "a" });
    state = panelReducer(state, { type: "start_compare", attachmentId: "b" });
    expect(state.compareWithId).toBe("b");
    state = panelReducer(state, { type: "open", attachmentId: "c" });
    expect(state.compareWithId).toBeNull();
  });

  it("does not compare an attachment with itself", () => {
    const state = panelReducer(INITIAL_PANEL_STATE, { type: "open", attachmentId: "a" });
    expect(panelReducer(state, { type: "start_compare", attachmentId: "a" })).toBe(state);
  });

  it("returns the same state when nothing changes, so React can skip work", () => {
    const state = panelReducer(INITIAL_PANEL_STATE, { type: "set_width", width: 300 });
    expect(panelReducer(state, { type: "set_width", width: 300 })).toBe(state);
    expect(panelReducer(INITIAL_PANEL_STATE, { type: "stop_compare" })).toBe(INITIAL_PANEL_STATE);
  });
});

describe("clampWidth", () => {
  it("keeps widths within the allowed range", () => {
    expect(clampWidth(10, 100, 500)).toBe(100);
    expect(clampWidth(900, 100, 500)).toBe(500);
    expect(clampWidth(300, 100, 500)).toBe(300);
  });
});
