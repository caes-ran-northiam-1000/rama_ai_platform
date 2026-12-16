import { describe, expect, it } from "vitest";
import {
  ASK_LIMITS, buildFileAskPayload, buildVideoAskPayload, pickEvenly, truncateText,
} from "./buildAskPayload";
import type { VideoAnalysis } from "../video/videoAnalysisSchema";
import type { VideoNote } from "../video/notesModel";

const clip = { id: "v1", name: "demo.mp4", media_type: "video/mp4", size: 1000 };

const analysis = (over: Partial<VideoAnalysis> = {}): VideoAnalysis => ({
  duration: 3725,
  scenes: [],
  frames: [],
  segments: [],
  transcript: "",
  dropped: 0,
  ...over,
});

describe("pickEvenly", () => {
  it("spreads picks across the whole list, including both ends", () => {
    expect(pickEvenly([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], 3)).toEqual([0, 5, 9]);
  });
  it("returns everything when there are fewer items than requested", () => {
    expect(pickEvenly([1, 2], 4)).toEqual([1, 2]);
    expect(pickEvenly([], 4)).toEqual([]);
  });
});

describe("truncateText", () => {
  it("leaves short text alone", () => {
    expect(truncateText("short", 10)).toEqual({ text: "short", truncated: false });
  });
  it("cuts at a word boundary and marks the cut", () => {
    const result = truncateText("alpha beta gamma delta", 14);
    expect(result.truncated).toBe(true);
    expect(result.text.endsWith("…")).toBe(true);
    expect(result.text.startsWith("alpha beta")).toBe(true);
  });
});

describe("buildVideoAskPayload", () => {
  it("puts the person's notes before the transcript, in time order", () => {
    const notes: VideoNote[] = [
      { id: "b", timestamp: 90, text: "later point" },
      { id: "a", timestamp: 5, text: "early point" },
    ];
    const payload = buildVideoAskPayload({ attachment: clip, analysis: analysis({
      segments: [{ start: 5, end: 7, text: "hello there" }],
    }), notes });
    const text = payload.text;
    expect(text.indexOf("early point")).toBeLessThan(text.indexOf("later point"));
    expect(text.indexOf("My timestamped notes")).toBeLessThan(text.indexOf("Transcript"));
    expect(text).toContain("[0:00:05] hello there");
    expect(text).toContain("1:02:05");
    expect(payload.attachmentIds).toEqual(["v1"]);
  });

  it("leaves out pending notes", () => {
    const payload = buildVideoAskPayload({
      attachment: clip,
      analysis: null,
      notes: [{ id: "p", timestamp: 1, text: "not saved yet", pending: true }],
    });
    expect(payload.text).not.toContain("not saved yet");
  });

  it("bounds the transcript and the number of images", () => {
    const long = Array.from({ length: 2000 }, (_, i) => `word${i}`).join(" ");
    const frames = Array.from({ length: 20 }, (_, i) => ({ timestamp: i, data: `img${i}`, mimeType: "image/jpeg" }));
    const payload = buildVideoAskPayload({
      attachment: clip,
      analysis: analysis({ segments: [{ start: 0, end: 1, text: long }], frames }),
      notes: [],
    });
    expect(payload.text).toContain("(excerpt)");
    expect(payload.text.length).toBeLessThan(ASK_LIMITS.maxTranscriptChars + 1000);
    expect(payload.images).toHaveLength(ASK_LIMITS.maxImages);
  });

  it("labels sampled images with their timestamps and limits claims to those frames", () => {
    const payload = buildVideoAskPayload({
      attachment: clip,
      analysis: analysis({
        scenes: [2, 17],
        frames: [
          { timestamp: 2, data: "opening", mimeType: "image/jpeg" },
          { timestamp: 17, data: "ending", mimeType: "image/jpeg" },
        ],
      }),
      notes: [],
    });

    expect(payload.text).toContain("Image 1: keyframe at 0:00:02");
    expect(payload.text).toContain("Image 2: keyframe at 0:00:17");
    expect(payload.text).toContain("do not infer events between sampled frames");
    expect(payload.text).toContain("Detected scene changes near 0:00:02, 0:00:17");
  });

  it("prioritizes the nearest frame and transcript segment for a focused timestamp", () => {
    const payload = buildVideoAskPayload({
      attachment: clip,
      analysis: analysis({
        frames: [
          { timestamp: 2, data: "early", mimeType: "image/jpeg" },
          { timestamp: 11, data: "focus", mimeType: "image/jpeg" },
          { timestamp: 19, data: "late", mimeType: "image/jpeg" },
        ],
        segments: [
          { start: 10, end: 12, text: "A person opens the door." },
          { start: 17, end: 18, text: "The person leaves." },
        ],
      }),
      notes: [],
      question: "What happens at the selected point?",
      focusTimestamp: 11,
    });
    expect(payload.images[0]?.data).toBe("focus");
    expect(payload.text).toContain("Question focus: 0:00:11");
    expect(payload.text).toContain("[0:00:10] A person opens the door.");
    expect(payload.text).toContain("[0:00:17] The person leaves.");
  });

  it("says plainly when a clip has no speech", () => {
    const payload = buildVideoAskPayload({ attachment: clip, analysis: analysis(), notes: [] });
    expect(payload.text).toContain("No speech transcript was available");
  });

  it("uses the person's own question when given one", () => {
    const payload = buildVideoAskPayload({ attachment: clip, analysis: null, notes: [], question: "Summarize the steps" });
    expect(payload.text.startsWith("Summarize the steps")).toBe(true);
  });
});

describe("buildFileAskPayload", () => {
  it("includes a text excerpt when one is supplied", () => {
    const payload = buildFileAskPayload({
      attachment: { id: "t1", name: "notes.txt", media_type: "text/plain", size: 12 },
      textExcerpt: "hello world",
    });
    expect(payload.text).toContain("hello world");
    expect(payload.images).toEqual([]);
  });

  it("passes selected OCR evidence separately from the general image excerpt", () => {
    const payload = buildFileAskPayload({
      attachment: { id: "i1", name: "diagram.png", media_type: "image/png", size: 12 },
      textExcerpt: "Title: Flow",
      question: "What does this label mean?",
      selectedEvidence: 'OCR text "Start" at normalized image bounds x=0.1, y=0.2.',
    });
    expect(payload.text).toContain("What does this label mean?");
    expect(payload.text).toContain("Selected evidence:");
    expect(payload.text).toContain('OCR text "Start"');
  });

  it("works without any text, for binary files", () => {
    const payload = buildFileAskPayload({
      attachment: { id: "p1", name: "deck.pptx", media_type: "application/vnd.ms-powerpoint", size: 99 },
    });
    expect(payload.text).toContain("deck.pptx");
    expect(payload.text).not.toContain("Contents");
  });
});
