import { describe, expect, it } from "vitest";
import { parseVideoAnalysis } from "./videoAnalysisSchema";

const goodFrame = { timestamp_s: 2, data: "AAAA", mime_type: "image/jpeg" };

describe("parseVideoAnalysis", () => {
  it("normalizes a well-formed result", () => {
    const result = parseVideoAnalysis({
      status: "ok",
      duration_s: 12,
      scene_timestamps_s: [0, 4.5],
      frames: [goodFrame],
      audio_transcript: "hello",
      audio_transcript_segments: [{ start: 0, end: 1.5, text: "hello" }],
    });
    expect(result).toEqual({
      duration: 12,
      scenes: [0, 4.5],
      frames: [{ timestamp: 2, data: "AAAA", mimeType: "image/jpeg" }],
      segments: [{ start: 0, end: 1.5, text: "hello" }],
      transcript: "hello",
      dropped: 0,
    });
  });

  it("drops malformed frames and segments and counts them", () => {
    const result = parseVideoAnalysis({
      duration_s: 10,
      frames: [goodFrame, { timestamp_s: "soon", data: "x" }, { timestamp_s: 1, data: "" }, { timestamp_s: 3, data: "BBBB", mime_type: "text/html" }],
      audio_transcript_segments: [
        { start: 0, end: 1, text: "ok" },
        { start: Number.NaN, end: 1, text: "nan start" },
        { start: 5, end: 2, text: "backwards" },
        { start: 1, end: 2, text: "   " },
        "not an object",
      ],
    });
    expect(result.frames).toHaveLength(1);
    expect(result.segments).toEqual([{ start: 0, end: 1, text: "ok" }]);
    // Two bad frames with empty or wrong data, one bad mime type, and four bad segments
    expect(result.dropped).toBe(7);
  });

  it("accepts the alternate timing field names the backend has used", () => {
    const result = parseVideoAnalysis({
      audio_transcript_segments: [{ start_s: 2, end_s: 3, text: "alt" }, { t0: 4, t1: 5, text: "t" }],
    });
    expect(result.segments).toEqual([
      { start: 2, end: 3, text: "alt" },
      { start: 4, end: 5, text: "t" },
    ]);
  });

  it("falls back to safe defaults for missing or invalid optional fields", () => {
    const result = parseVideoAnalysis({ duration_s: -3, scene_timestamps_s: [1, "x", -2] });
    expect(result.duration).toBe(0);
    expect(result.scenes).toEqual([1]);
    expect(result.transcript).toBe("");
  });

  it("throws when the top-level payload is not an object", () => {
    expect(() => parseVideoAnalysis("nope")).toThrow(/not recognized/);
    expect(() => parseVideoAnalysis(null)).toThrow(/not recognized/);
  });
});
