import { parseVtt, type SubtitleCue } from "./vtt";

/** Parses SubRip text by normalizing comma milliseconds to WebVTT timestamps. */
export function parseSrt(input: string): SubtitleCue[] {
  const normalized = input
    .replace(/^\uFEFF/, "")
    .replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, "$1.$2");
  return parseVtt(`WEBVTT\n\n${normalized}`);
}

/** Converts a basic SRT file to WebVTT syntax. */
export function srtToVtt(input: string): string {
  const body = input.replace(/^\uFEFF/, "").replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, "$1.$2");
  return `WEBVTT\n\n${body}`;
}
