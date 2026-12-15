import { describe, expect, it } from "vitest";
import { analysisReducer, INITIAL_ANALYSIS } from "./analysisState";

describe("analysisReducer", () => {
  it("moves through start, job, progress, and ready", () => {
    let state = analysisReducer(INITIAL_ANALYSIS, { type: "start" });
    expect(state).toEqual({ phase: "running", jobId: null, progress: null });
    state = analysisReducer(state, { type: "job", jobId: "j1" });
    state = analysisReducer(state, { type: "progress", progress: 0.4 });
    expect(state).toEqual({ phase: "running", jobId: "j1", progress: 0.4 });
    const analysis = { duration: 1, scenes: [], frames: [], segments: [], transcript: "", dropped: 0 };
    expect(analysisReducer(state, { type: "ready", analysis })).toEqual({ phase: "ready", analysis });
  });

  it("ignores progress and job updates when no job is running", () => {
    expect(analysisReducer(INITIAL_ANALYSIS, { type: "progress", progress: 0.9 })).toBe(INITIAL_ANALYSIS);
    expect(analysisReducer(INITIAL_ANALYSIS, { type: "job", jobId: "x" })).toBe(INITIAL_ANALYSIS);
  });

  it("reset returns to idle from any phase", () => {
    const failed = analysisReducer(INITIAL_ANALYSIS, { type: "failed", message: "boom" });
    expect(analysisReducer(failed, { type: "reset" })).toEqual({ phase: "idle" });
  });
});
