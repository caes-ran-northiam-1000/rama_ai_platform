import type { VideoAnalysis } from "./videoAnalysisSchema";
import type { VideoNote } from "./notesModel";

export interface Cue {
  start: number;
  end: number;
  text: string;
}

/** How long a note stays on screen when there is no later note to end it. */
export const DEFAULT_CUE_SECONDS = 4;

function pad(value: number, width: number): string {
  return String(value).padStart(width, "0");
}

/** HH:MM:SS with a separator before the milliseconds: "," for SRT and "." for WebVTT. */
export function formatCueTime(seconds: number, separator: "," | "."): string {
  const totalMs = Math.round(Math.max(0, seconds) * 1000);
  const ms = totalMs % 1000;
  const totalSeconds = Math.floor(totalMs / 1000);
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = totalSeconds % 60;
  return `${pad(h, 2)}:${pad(m, 2)}:${pad(s, 2)}${separator}${pad(ms, 3)}`;
}

/**
 * Turns notes into cues. Each note shows from its timestamp until the next note starts, or for
 * DEFAULT_CUE_SECONDS when it is the last one. Cues never run past the end of the video.
 */
export function notesToCues(notes: readonly VideoNote[], duration?: number): Cue[] {
  const ordered = notes
    .filter((note) => !note.pending)
    .slice()
    .sort((a, b) => a.timestamp - b.timestamp);
  return ordered.map((note, index) => {
    const next = ordered[index + 1];
    let end = next ? next.timestamp : note.timestamp + DEFAULT_CUE_SECONDS;
    if (duration && duration > 0) end = Math.min(end, duration);
    if (end <= note.timestamp) end = note.timestamp + 0.5;
    return { start: note.timestamp, end, text: cueText(note.text) };
  });
}

export function segmentsToCues(analysis: Pick<VideoAnalysis, "segments">): Cue[] {
  return analysis.segments.map((segment) => ({
    start: segment.start,
    end: Math.max(segment.end, segment.start + 0.1),
    text: cueText(segment.text),
  }));
}

/**
 * Cue text must not contain a blank line or the "-->" marker, or the file stops parsing.
 * Applied at serialization, so any caller gets valid output.
 */
export function cueText(text: string): string {
  return text
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((line) => line.replace(/-->/g, "→").trim())
    .filter((line) => line.length > 0)
    .join("\n");
}

export function cuesToSrt(cues: readonly Cue[]): string {
  const blocks = cues.map(
    (cue, index) =>
      `${index + 1}\n${formatCueTime(cue.start, ",")} --> ${formatCueTime(cue.end, ",")}\n${cueText(cue.text)}`,
  );
  return blocks.length ? `${blocks.join("\n\n")}\n` : "";
}

export function cuesToVtt(cues: readonly Cue[]): string {
  const blocks = cues.map(
    (cue) => `${formatCueTime(cue.start, ".")} --> ${formatCueTime(cue.end, ".")}\n${cueText(cue.text)}`,
  );
  return `WEBVTT\n\n${blocks.join("\n\n")}${blocks.length ? "\n" : ""}`;
}

/** Escapes characters that would change how a note renders inside markdown. */
export function escapeMarkdown(text: string): string {
  return text.replace(/([\\`*_[\]<>|])/g, "\\$1").replace(/^#/, "\\#");
}

export function formatNoteTime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h}:${pad(m, 2)}:${pad(s, 2)}`;
}

export function notesToMarkdown(title: string, notes: readonly VideoNote[]): string {
  const ordered = notes
    .filter((note) => !note.pending)
    .slice()
    .sort((a, b) => a.timestamp - b.timestamp);
  const heading = `# ${title.replace(/\r?\n/g, " ").trim() || "Video notes"}`;
  if (ordered.length === 0) return `${heading}\n\nNo notes yet.\n`;
  const lines = ordered.map(
    (note) => `- **${formatNoteTime(note.timestamp)}** ${escapeMarkdown(note.text).replace(/\r?\n/g, " ")}`,
  );
  return `${heading}\n\n${lines.join("\n")}\n`;
}

/** Triggers a browser download for generated text. Revokes the URL after the click lands. */
export function downloadText(filename: string, mimeType: string, content: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: `${mimeType};charset=utf-8` }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
