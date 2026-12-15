import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useVideoAnalysis } from "./useVideoAnalysis";
import type { JobStatus, VideoAnalysisApi } from "./videoAnalysisApi";

/** A deferred promise, so a test decides exactly when a server response arrives. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const done: JobStatus = {
  status: "succeeded",
  result: { duration_s: 5, frames: [], audio_transcript: "done", audio_transcript_segments: [] },
};

function fakeApi(overrides: Partial<VideoAnalysisApi> = {}) {
  const api = {
    startJob: vi.fn(async (_id: string) => `job-${_id}`),
    getJob: vi.fn(async (_jobId: string, _signal?: AbortSignal): Promise<JobStatus> => ({ status: "running", progress: 0.5 })),
    cancelJob: vi.fn(async (_jobId: string) => undefined),
    ...overrides,
  };
  return api as typeof api & VideoAnalysisApi;
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useVideoAnalysis", () => {
  it("runs a job from start to ready and parses the result", async () => {
    const api = fakeApi({ getJob: vi.fn<(jobId: string, signal?: AbortSignal) => Promise<JobStatus>>().mockResolvedValueOnce({ status: "running", progress: 0.3 }).mockResolvedValue(done) });
    const { result } = renderHook(() => useVideoAnalysis("clip-1", api));

    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.state).toMatchObject({ phase: "running", jobId: "job-clip-1", progress: 0.3 });

    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(result.current.state.phase).toBe("ready");
    expect(result.current.busy).toBe(false);
  });

  it("aborts the poll loop and cancels the server job on unmount", async () => {
    const api = fakeApi();
    const { result, unmount } = renderHook(() => useVideoAnalysis("clip-1", api));
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });

    unmount();
    expect(api.cancelJob).toHaveBeenCalledWith("job-clip-1");
  });

  it("resets and cancels the old job when the attachment changes, so a clip's timeline never appears on another", async () => {
    const oldResponse = deferred<JobStatus>();
    const api = fakeApi({
      getJob: vi.fn((jobId: string): Promise<JobStatus> => (jobId === "job-clip-a" ? oldResponse.promise : Promise.resolve({ status: "running" as const }))),
    });
    const { result, rerender } = renderHook(({ id }) => useVideoAnalysis(id, api), {
      initialProps: { id: "clip-a" as string | undefined },
    });
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });

    rerender({ id: "clip-b" });
    expect(result.current.state).toEqual({ phase: "idle" });
    expect(api.cancelJob).toHaveBeenCalledWith("job-clip-a");

    // The old clip's response finally arrives. It must not touch the new clip's state.
    await act(async () => { oldResponse.resolve(done); await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.state).toEqual({ phase: "idle" });
  });

  it("drops a superseded run's late result when a newer run has started", async () => {
    const first = deferred<JobStatus>();
    const api = fakeApi({
      startJob: vi.fn().mockResolvedValueOnce("job-1").mockResolvedValueOnce("job-2"),
      getJob: vi.fn((jobId: string) => (jobId === "job-1" ? first.promise : new Promise<JobStatus>(() => {}))),
    });
    const { result } = renderHook(() => useVideoAnalysis("clip", api));
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });

    await act(async () => { first.resolve(done); await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.state.phase).toBe("running");
    expect(api.cancelJob).toHaveBeenCalledWith("job-1");
  });

  it("marks the analysis failed after repeated poll errors, not on the first", async () => {
    const api = fakeApi({ getJob: vi.fn().mockRejectedValue(new Error("network down")) });
    const { result } = renderHook(() => useVideoAnalysis("clip", api));
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(result.current.state.phase).toBe("running");

    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(result.current.state).toEqual({ phase: "failed", message: "network down" });
  });

  it("reports a malformed result as a failure instead of rendering it", async () => {
    const api = fakeApi({ getJob: vi.fn<(jobId: string, signal?: AbortSignal) => Promise<JobStatus>>().mockResolvedValue({ status: "succeeded", result: "garbage" }) });
    const { result } = renderHook(() => useVideoAnalysis("clip", api));
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(result.current.state).toEqual({ phase: "failed", message: expect.stringMatching(/not recognized/) });
  });

  it("cancel stops polling and moves to cancelled", async () => {
    const api = fakeApi();
    const { result } = renderHook(() => useVideoAnalysis("clip", api));
    act(() => result.current.start());
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    act(() => result.current.cancel());
    expect(result.current.state).toEqual({ phase: "cancelled" });
    expect(api.cancelJob).toHaveBeenCalledWith("job-clip");
  });
});
