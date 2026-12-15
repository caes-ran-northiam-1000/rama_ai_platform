import type { MessageAttachment } from "../../../types";
import { formatTime } from "preview-kit";
import type { VideoAnalysis } from "../video/videoAnalysisSchema";
import type { VideoNote } from "../video/notesModel";

export interface AskImage {
  mediaType: string;
  /** Base64 without a data: prefix. */
  data: string;
}

/** What "Ask Claude about this" puts into the composer. */
export interface AskPayload {
  text: string;
  attachmentIds: string[];
  images: AskImage[];
}

export const ASK_LIMITS = {
  /** Transcript characters included. Notes are always included in full, up to `maxNotes`. */
  maxTranscriptChars: 12_000,
  maxNotes: 200,
  maxImages: 4,
} as const;

/** Picks `count` items spread evenly across the list, always including the first and last when possible. */
export function pickEvenly<T>(items: readonly T[], count: number): T[] {
  if (count <= 0 || items.length === 0) return [];
  if (items.length <= count) return [...items];
  if (count === 1) return [items[0]!];
  const picked: T[] = [];
  for (let i = 0; i < count; i++) {
    picked.push(items[Math.round((i * (items.length - 1)) / (count - 1))]!);
  }
  return picked;
}

/** Cuts text at a word boundary near `max` characters, and says that it did. */
export function truncateText(text: string, max: number): { text: string; truncated: boolean } {
  if (text.length <= max) return { text, truncated: false };
  const cut = text.lastIndexOf(" ", max);
  const end = cut > max * 0.8 ? cut : max;
  return { text: `${text.slice(0, end).trimEnd()}…`, truncated: true };
}

export interface VideoAskInput {
  attachment: MessageAttachment;
  analysis: VideoAnalysis | null;
  notes: readonly VideoNote[];
  question?: string;
}

/**
 * Builds the context for a video. Notes come first, since they are the person's own judgment,
 * then the transcript, then a few keyframes. Everything is bounded so a long clip can't blow up
 * the message.
 */
export function buildVideoAskPayload(input: VideoAskInput): AskPayload {
  const { attachment, analysis, question } = input;
  const notes = input.notes
    .filter((note) => !note.pending)
    .slice()
    .sort((a, b) => a.timestamp - b.timestamp)
    .slice(0, ASK_LIMITS.maxNotes);

  const parts: string[] = [];
  parts.push(
    question?.trim() ||
      `Please review this video and help me with it.`,
  );
  parts.push(`Video: "${attachment.name}"${analysis ? ` (${formatTime(analysis.duration)})` : ""}.`);

  if (notes.length > 0) {
    parts.push(
      "My timestamped notes:\n" +
        notes.map((note) => `- ${formatTime(note.timestamp)} ${note.text}`).join("\n"),
    );
  }

  if (analysis && analysis.segments.length > 0) {
    const transcript = analysis.segments
      .map((segment) => `[${formatTime(segment.start)}] ${segment.text}`)
      .join("\n");
    const { text, truncated } = truncateText(transcript, ASK_LIMITS.maxTranscriptChars);
    parts.push(`Transcript${truncated ? " (excerpt)" : ""}:\n${text}`);
  } else if (analysis) {
    parts.push("No speech transcript was available for this clip.");
  }

  const images = analysis
    ? pickEvenly(analysis.frames, ASK_LIMITS.maxImages).map((frame) => ({
        mediaType: frame.mimeType,
        data: frame.data,
      }))
    : [];

  return { text: parts.join("\n\n"), attachmentIds: [attachment.id], images };
}

/** Context for any other attachment. Includes a short text excerpt when the host has one. */
export function buildFileAskPayload(input: {
  attachment: MessageAttachment;
  textExcerpt?: string;
  question?: string;
}): AskPayload {
  const { attachment, textExcerpt, question } = input;
  const parts = [question?.trim() || "Please help me with this file."];
  parts.push(`File: "${attachment.name}" (${attachment.media_type || "unknown type"}, ${attachment.size} bytes).`);
  if (textExcerpt && textExcerpt.trim()) {
    const { text, truncated } = truncateText(textExcerpt, ASK_LIMITS.maxTranscriptChars);
    parts.push(`Contents${truncated ? " (excerpt)" : ""}:\n${text}`);
  }
  return { text: parts.join("\n\n"), attachmentIds: [attachment.id], images: [] };
}
