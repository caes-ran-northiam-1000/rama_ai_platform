import { describe, expect, it } from "vitest";
import { parseSrt, parseVtt } from "preview-kit";
import {
  cuesToSrt, cuesToVtt, escapeMarkdown, formatCueTime, notesToCues, notesToMarkdown,
  sceneBriefToMarkdown, segmentsToCues,
} from "./notesExport";

describe("formatCueTime", () => {
  it("uses the separator each format expects and includes hours", () => {
    expect(formatCueTime(3723.5, ",")).toBe("01:02:03,500");
    expect(formatCueTime(3723.5, ".")).toBe("01:02:03.500");
    expect(formatCueTime(-1, ",")).toBe("00:00:00,000");
  });
});

describe("notesToCues", () => {
  it("ends each note where the next one starts, and caps the last at the duration", () => {
    const cues = notesToCues(
      [
        { id: "b", timestamp: 10, text: "second" },
        { id: "a", timestamp: 2, text: "first" },
        { id: "p", timestamp: 4, text: "pending", pending: true },
      ],
      12,
    );
    expect(cues).toEqual([
      { start: 2, end: 10, text: "first" },
      { start: 10, end: 12, text: "second" },
    ]);
  });

  it("gives a final note a default length, still capped at the duration", () => {
    const cues = notesToCues([{ id: "a", timestamp: 30, text: "late" }], 32);
    expect(cues[0]).toEqual({ start: 30, end: 32, text: "late" });
  });
});

describe("cue output round-trips through the library's own parsers", () => {
  const cues = [
    { start: 0, end: 2.5, text: "Opening line" },
    { start: 3661.25, end: 3665, text: "An hour in, two lines\nsecond line" },
  ];

  it("SRT parses back to the same cues", () => {
    const parsed = parseSrt(cuesToSrt(cues));
    expect(parsed.map((c) => [c.start, c.end, c.text])).toEqual(cues.map((c) => [c.start, c.end, c.text]));
  });

  it("WebVTT parses back to the same cues", () => {
    const parsed = parseVtt(cuesToVtt(cues));
    expect(parsed.map((c) => [c.start, c.end, c.text])).toEqual(cues.map((c) => [c.start, c.end, c.text]));
  });

  it("a cue containing the arrow marker or a blank line does not break the file", () => {
    const tricky = [{ start: 1, end: 2, text: "a --> b\n\nafter blank" }];
    const parsed = parseVtt(cuesToVtt(tricky));
    expect(parsed).toHaveLength(1);
    expect(parsed[0]!.text).not.toContain("-->");
  });

  it("empty input yields a valid empty file", () => {
    expect(cuesToVtt([])).toBe("WEBVTT\n\n");
    expect(cuesToSrt([])).toBe("");
  });
});

describe("transcript export", () => {
  it("builds cues from analysis segments and keeps their timing", () => {
    expect(segmentsToCues({ segments: [{ start: 1, end: 3, text: "hi" }] })).toEqual([
      { start: 1, end: 3, text: "hi" },
    ]);
  });
});

describe("markdown export", () => {
  it("escapes markdown characters inside note text", () => {
    // Only a leading "#" makes a heading, so only that one needs escaping
    expect(escapeMarkdown("*bold* [link](x) # title")).toBe("\\*bold\\* \\[link\\](x) # title");
    expect(escapeMarkdown("# heading")).toBe("\\# heading");
  });

  it("lists notes in time order with h:mm:ss stamps", () => {
    const md = notesToMarkdown("Clip", [
      { id: "b", timestamp: 3723, text: "later" },
      { id: "a", timestamp: 5, text: "early" },
    ]);
    expect(md).toBe("# Clip\n\n- **0:00:05** early\n- **1:02:03** later\n");
  });

  it("states plainly when there are no notes", () => {
    expect(notesToMarkdown("", [])).toBe("# Video notes\n\nNo notes yet.\n");
  });

  it("exports scenes with their nearest preceding frame, transcript, and saved notes", () => {
    const report = sceneBriefToMarkdown("Clip", {
      duration: 20,
      scenes: [10, 5, 10],
      frames: [
        { timestamp: 4, data: "frame-a", mimeType: "image/jpeg" },
        { timestamp: 9, data: "frame-b", mimeType: "image/jpeg" },
      ],
      segments: [
        { start: 5, end: 7, text: "The speaker enters." },
        { start: 10, end: 12, text: "A door closes." },
      ],
      transcript: "ignored raw transcript",
      dropped: 0,
    }, [
      { id: "later", timestamp: 12, text: "Check the door" },
      { id: "pending", timestamp: 8, text: "Not saved", pending: true },
    ]);

    expect(report).toContain("- **0:00:05**: Keyframe: 0:00:04. Transcript: The speaker enters.");
    expect(report).toContain("- **0:00:10**: Keyframe: 0:00:09. Transcript: A door closes.");
    expect(report).toContain("## Timestamped transcript\n\n- **0:00:05** The speaker enters.");
    expect(report).toContain("- **0:00:12** Check the door");
    expect(report).not.toContain("Not saved");
  });
});
