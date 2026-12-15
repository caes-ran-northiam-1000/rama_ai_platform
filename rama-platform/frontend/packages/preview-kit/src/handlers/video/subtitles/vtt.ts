export interface SubtitleCue {
  id: string | null;
  start: number;
  end: number;
  text: string;
}

function timestampToSeconds(value: string): number | null {
  const match = /^(?:(\d{2,}):)?(\d{2}):(\d{2})[.,](\d{3})$/.exec(value.trim());
  if (!match) return null;
  const hours = Number(match[1] ?? 0);
  const minutes = Number(match[2]);
  const seconds = Number(match[3]);
  const milliseconds = Number(match[4]);
  if (minutes > 59 || seconds > 59) return null;
  return hours * 3600 + minutes * 60 + seconds + milliseconds / 1000;
}

/** Parses WebVTT cues. Styling blocks and metadata are ignored. */
export function parseVtt(input: string): SubtitleCue[] {
  const lines = input.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n").split("\n");
  const cues: SubtitleCue[] = [];
  let index = 0;
  while (index < lines.length) {
    let line = lines[index]!.trim();
    if (!line || line === "WEBVTT" || line.startsWith("NOTE") || line.startsWith("STYLE") || line.startsWith("REGION")) {
      index++;
      continue;
    }
    let id: string | null = null;
    if (!line.includes("-->")) {
      id = line;
      index++;
      line = lines[index]?.trim() ?? "";
    }
    const timing = /^(\S+)\s+-->\s+(\S+)(?:\s+.*)?$/.exec(line);
    if (!timing) {
      index++;
      continue;
    }
    const start = timestampToSeconds(timing[1]!);
    const end = timestampToSeconds(timing[2]!);
    index++;
    const text: string[] = [];
    while (index < lines.length && lines[index]!.trim() !== "") text.push(lines[index++]!);
    if (start !== null && end !== null && end > start) {
      cues.push({ id, start, end, text: text.join("\n") });
    }
  }
  return cues;
}
