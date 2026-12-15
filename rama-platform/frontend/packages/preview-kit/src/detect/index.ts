import type { DetectedType, PreviewCategory, PreviewHandler, PreviewSource } from "../types/handler";
import { MAX_SIGNATURE_BYTES, SIGNATURES, matchesAt } from "./signatures";
import { classifyZipEntries, readZipEntryNames } from "./ooxml";

export interface DetectOptions {
  /** Handlers to consider. Order does not matter; priority decides. */
  handlers: readonly PreviewHandler[];
  /** Bytes to read from the start of the file for magic-byte checks. */
  headBytes?: number;
  /** Bytes to read from the end of the file for ZIP central directory lookup. */
  tailBytes?: number;
}

const DEFAULT_TAIL_BYTES = 66_000; // EOCD (22) + max comment (65535), rounded up
const DEFAULT_HEAD_BYTES = 512;

/**
 * Reads the bytes detection needs from a source. Never reads the whole file.
 * URL sources are not supported here; the caller must fetch them into a Blob first.
 */
export async function readDetectionBytes(
  source: PreviewSource,
  headBytes: number,
  tailBytes: number,
): Promise<{ head: Uint8Array; tail: Uint8Array; size: number; name: string }> {
  if (source.kind === "url") {
    throw new Error("readDetectionBytes: URL sources must be resolved to a Blob first");
  }

  const blob: Blob = source.kind === "file" ? source.file : source.blob;
  const name = source.kind === "file" ? source.file.name : source.name;
  const size = blob.size;

  const head = new Uint8Array(await blob.slice(0, Math.min(headBytes, size)).arrayBuffer());
  const tailStart = Math.max(0, size - tailBytes);
  const tail = new Uint8Array(await blob.slice(tailStart).arrayBuffer());

  return { head, tail, size, name };
}

/** Lowercase extension without the dot, or "" if none. */
export function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  if (dot < 0 || dot === name.length - 1) return "";
  return name.slice(dot + 1).toLowerCase();
}

/**
 * Picks the best handler for a file.
 *
 * Strategy:
 *   1. Magic bytes give the strongest evidence, including ZIP-family disambiguation.
 *   2. Extension is used as a tiebreaker or as the only signal when bytes are inconclusive.
 *   3. Among matches, the handler with the highest `priority` wins.
 *
 * Returns null when nothing matches. The caller then renders the fallback.
 */
export async function detectFileType(
  source: PreviewSource,
  options: DetectOptions,
): Promise<DetectedType | null> {
  const { handlers } = options;
  const headBytes = options.headBytes ?? DEFAULT_HEAD_BYTES;
  const tailBytes = options.tailBytes ?? DEFAULT_TAIL_BYTES;

  const { head, tail, size, name } = await readDetectionBytes(source, headBytes, tailBytes);
  const ext = extensionOf(name);

  const sigFormat = sniffFormat(head);
  // Only ZIP-family files need the central directory read
  const refinedFormat =
    sigFormat === "zip" ? refineZip(tail, size - tail.length) : sigFormat === "matroska" ? "matroska" : sigFormat;

  const candidates = handlers
    .map((handler) => scoreHandler(handler, { head, ext, sigFormat: refinedFormat }))
    .filter((c): c is Scored => c !== null)
    .sort((a, b) => b.score - a.score);

  const best = candidates[0];
  if (!best) return null;

  return {
    handlerId: best.handler.id,
    category: best.handler.category as PreviewCategory,
    extension: ext,
    mime: best.handler.mimeTypes?.[0],
    confidence: Math.min(1, best.score / 100),
  };
}

interface Scored {
  handler: PreviewHandler;
  score: number;
}

interface ScoreInput {
  head: Uint8Array;
  ext: string;
  sigFormat: string | null;
}

/**
 * Scores one handler against the evidence. Scores are integers on a 0–100 scale:
 *   - Magic-byte match with a matching extension: 80 + handler.priority scaled down
 *   - Magic-byte match alone: 60
 *   - Extension match alone: 40
 *   - Handler's own `detect()` confirms: adds 15
 *   - Weak candidate formats ("json-candidate", "avi-candidate") never match on their own
 * Handler priority contributes up to 10 points, so it breaks ties without overriding evidence.
 */
function scoreHandler(handler: PreviewHandler, input: ScoreInput): Scored | null {
  const extMatch = handler.extensions.includes(input.ext);
  const sigMatch = input.sigFormat !== null && formatMatchesHandler(input.sigFormat, handler);
  const customMatch = handler.detect ? safeDetect(handler, input.head) : false;

  if (!extMatch && !sigMatch && !customMatch) return null;

  let score = 0;
  if (sigMatch && extMatch) score = 80;
  else if (sigMatch) score = 60;
  else if (customMatch && extMatch) score = 70;
  else if (customMatch) score = 55;
  else score = 40; // extension only

  if (customMatch && (sigMatch || extMatch)) score += 15;

  const priorityBonus = Math.round(Math.min(100, Math.max(0, handler.priority ?? 50)) / 10);
  score += priorityBonus;

  return { handler, score: Math.min(100, score) };
}

/**
 * Runs a handler's own byte check. A throwing check counts as no match,
 * so one broken plugin cannot break detection for everything else.
 */
function safeDetect(handler: PreviewHandler, head: Uint8Array): boolean {
  try {
    return handler.detect ? handler.detect(head.subarray(0, handler.signatureBytes ?? 16)) : false;
  } catch {
    return false;
  }
}

/**
 * Maps a sniffed format to the handler ids that accept it.
 * Built-in ids are kept here so the mapping lives in one place.
 */
const FORMAT_TO_HANDLERS: Record<string, readonly string[]> = {
  pdf: ["pdf"],
  png: ["image"],
  jpeg: ["image"],
  gif: ["image"],
  webp: ["image"],
  bmp: ["image"],
  ico: ["image"],
  wav: ["audio"],
  mp3: ["audio"],
  ogg: ["audio"],
  flac: ["audio"],
  mp4: ["video", "audio"],
  matroska: ["video"],
  "avi-candidate": ["video"],
  riff: ["audio", "video"],
  rtf: ["rtf"],
  glb: ["model3d"],
  docx: ["docx"],
  xlsx: ["xlsx"],
  pptx: ["pptx"],
  zip: ["archive"],
  rar: ["archive"],
  "7z": ["archive"],
};

function formatMatchesHandler(format: string, handler: PreviewHandler): boolean {
  return FORMAT_TO_HANDLERS[format]?.includes(handler.id) ?? false;
}

/**
 * Returns the first signature format that matches, or null.
 * Weak hints are returned too; scoreHandler decides how much weight they get.
 */
function sniffFormat(head: Uint8Array): string | null {
  const window = head.subarray(0, MAX_SIGNATURE_BYTES);
  for (const sig of SIGNATURES) {
    if (matchesAt(window, sig.bytes, sig.offset)) {
      // "riff" alone is ambiguous; the WAVE/WEBP sub-signatures refine it
      if (sig.format === "riff") continue;
      return sig.format;
    }
  }
  return null;
}

/** Resolves OOXML and plain ZIP from the central directory. */
function refineZip(tail: Uint8Array, tailStart: number): string {
  return classifyZipEntries(readZipEntryNames(tail, tailStart));
}
