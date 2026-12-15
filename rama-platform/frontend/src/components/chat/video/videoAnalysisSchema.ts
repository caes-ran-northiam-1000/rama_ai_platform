import { z } from "zod";

/**
 * Boundary validation for the video analysis result. Every field is checked here, so the
 * render path only sees well-formed data. Malformed frames and segments are dropped and
 * counted, rather than failing the whole analysis.
 */

const finiteNumber = z.number().finite();

const frameSchema = z.object({
  timestamp_s: finiteNumber.nonnegative(),
  data: z.string().min(1),
  mime_type: z.string().regex(/^image\/(jpeg|png|webp)$/).default("image/jpeg"),
});

const segmentSchema = z
  .object({
    start: finiteNumber.nonnegative(),
    end: finiteNumber.nonnegative(),
    text: z.string().trim().min(1),
  })
  .refine((segment) => segment.end >= segment.start, { message: "end before start" });

/** Accepts either field name the transcription backend has used, and rejects everything else. */
const rawSegmentSchema = z
  .object({
    start: finiteNumber.optional(),
    start_s: finiteNumber.optional(),
    t0: finiteNumber.optional(),
    end: finiteNumber.optional(),
    end_s: finiteNumber.optional(),
    t1: finiteNumber.optional(),
    text: z.string(),
  })
  .transform((raw, ctx) => {
    const start = raw.start ?? raw.start_s ?? raw.t0 ?? 0;
    const end = raw.end ?? raw.end_s ?? raw.t1 ?? start;
    const parsed = segmentSchema.safeParse({ start, end, text: raw.text });
    if (!parsed.success) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, message: "malformed segment" });
      return z.NEVER;
    }
    return parsed.data;
  });

const resultSchema = z.object({
  status: z.literal("ok").optional(),
  duration_s: finiteNumber.nonnegative().catch(0),
  scene_timestamps_s: z.array(z.unknown()).catch([]),
  frames: z.array(z.unknown()).catch([]),
  audio_transcript: z.string().catch(""),
  audio_transcript_segments: z.array(z.unknown()).catch([]),
});

export interface VideoFrame {
  timestamp: number;
  data: string;
  mimeType: string;
}

export interface VideoSegment {
  start: number;
  end: number;
  text: string;
}

export interface VideoAnalysis {
  duration: number;
  scenes: number[];
  frames: VideoFrame[];
  segments: VideoSegment[];
  transcript: string;
  /** How many frames or segments were malformed and therefore skipped. */
  dropped: number;
}

/** Parses an untrusted analysis payload. Throws only when the top-level shape is unusable. */
export function parseVideoAnalysis(input: unknown): VideoAnalysis {
  const parsed = resultSchema.safeParse(input);
  if (!parsed.success) throw new Error("The video analysis response was not recognized.");
  const raw = parsed.data;

  let dropped = 0;

  const frames: VideoFrame[] = [];
  for (const item of raw.frames) {
    const result = frameSchema.safeParse(item);
    if (result.success) {
      frames.push({
        timestamp: result.data.timestamp_s,
        data: result.data.data,
        mimeType: result.data.mime_type,
      });
    } else {
      dropped++;
    }
  }

  const segments: VideoSegment[] = [];
  for (const item of raw.audio_transcript_segments) {
    const result = rawSegmentSchema.safeParse(item);
    if (result.success) segments.push(result.data);
    else dropped++;
  }

  const scenes = raw.scene_timestamps_s.flatMap((value) => {
    const n = typeof value === "number" ? value : Number.NaN;
    return Number.isFinite(n) && n >= 0 ? [n] : [];
  });

  return {
    duration: raw.duration_s,
    scenes,
    frames,
    segments,
    transcript: raw.audio_transcript,
    dropped,
  };
}
