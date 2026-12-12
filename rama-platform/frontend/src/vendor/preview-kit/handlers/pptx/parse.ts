import { XMLParser } from "fast-xml-parser";
import type {
  Box,
  DeckModel,
  ImageAsset,
  ParagraphModel,
  SlideModel,
  SlideShape,
} from "./types";

export interface ParseLimits {
  maxSlides: number;
  maxImages: number;
  maxImageBytes: number;
}

export const DEFAULT_LIMITS: ParseLimits = {
  maxSlides: 300,
  maxImages: 200,
  maxImageBytes: 5 * 1024 * 1024,
};

type XmlNode = Record<string, unknown>;

/** Elements that can repeat. Forcing arrays keeps access uniform. */
const ARRAY_TAGS = new Set(["p:sldId", "p:sp", "p:pic", "a:p", "a:r", "Relationship"]);

/** Namespace prefixes stay in place, so `r:id` and `p:sldId id` never collide. */
const xml = new XMLParser({
  ignoreAttributes: false,
  attributeNamePrefix: "@_",
  parseTagValue: false,
  parseAttributeValue: false,
  trimValues: false,
  isArray: (name) => ARRAY_TAGS.has(name),
});

const MIME_BY_EXT: Record<string, string> = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  bmp: "image/bmp",
  webp: "image/webp",
  svg: "image/svg+xml",
};

/** Builds a deck model from unzipped parts keyed by path, e.g. "ppt/slides/slide1.xml". */
export function parseDeck(
  files: Record<string, Uint8Array>,
  limits: ParseLimits = DEFAULT_LIMITS,
): DeckModel {
  const presXml = readText(files, "ppt/presentation.xml");
  if (presXml === null) {
    throw new Error("This doesn't look like a PowerPoint presentation.");
  }

  const presentation = child(parse(presXml), "p:presentation");
  const size = child(presentation, "p:sldSz");
  const width = Number(attr(size, "cx")) || 9144000;
  const height = Number(attr(size, "cy")) || 6858000;

  // Slide order comes from sldIdLst, not from file names
  const presRels = relationships(files, "ppt/_rels/presentation.xml.rels", "ppt");
  const slidePaths = children(child(presentation, "p:sldIdLst"), "p:sldId")
    .map((s) => presRels.get(attr(s, "r:id") ?? ""))
    .filter((p): p is string => p !== undefined && p.startsWith("ppt/slides/"));

  const ctx: BuildContext = {
    files,
    limits,
    images: [],
    imageIndex: new Map(),
  };

  const slides: SlideModel[] = [];
  slidePaths.slice(0, limits.maxSlides).forEach((slidePath, i) => {
    const xmlText = readText(files, slidePath);
    if (xmlText === null) return;
    const dir = dirname(slidePath);
    const rels = relationships(files, `${dir}/_rels/${basename(slidePath)}.rels`, dir);
    slides.push(parseSlide(xmlText, i + 1, rels, ctx));
  });

  return {
    width,
    height,
    slides,
    images: ctx.images,
    truncated: slidePaths.length > limits.maxSlides,
  };
}

interface BuildContext {
  files: Record<string, Uint8Array>;
  limits: ParseLimits;
  images: ImageAsset[];
  imageIndex: Map<string, number>;
}

function parseSlide(
  xmlText: string,
  number: number,
  rels: Map<string, string>,
  ctx: BuildContext,
): SlideModel {
  const root = child(parse(xmlText), "p:sld");
  const tree = child(child(root, "p:cSld"), "p:spTree");

  const shapes: SlideShape[] = [];
  let title: string | null = null;

  for (const sp of children(tree, "p:sp")) {
    const box = boxOf(sp, "p:spPr");
    if (!box) continue;
    const paragraphs = paragraphsOf(child(sp, "p:txBody"));
    if (paragraphs.every((p) => p.text.trim() === "")) continue;

    if (title === null && isTitle(sp)) {
      title = paragraphs.map((p) => p.text).join(" ").trim() || null;
    }
    shapes.push({ kind: "text", box, paragraphs });
  }

  for (const pic of children(tree, "p:pic")) {
    const box = boxOf(pic, "p:spPr");
    const embed = attr(child(child(pic, "p:blipFill"), "a:blip"), "r:embed");
    const path = embed ? rels.get(embed) : undefined;
    const index = path ? imageAt(path, ctx) : null;
    if (box && index !== null) {
      shapes.push({ kind: "image", box, imageIndex: index });
    }
  }

  return { number, title, shapes };
}

function paragraphsOf(txBody: XmlNode | undefined): ParagraphModel[] {
  return children(txBody, "a:p").map((p) => {
    const runs = children(p, "a:r");
    const text = runs.map(textFromRun).join("");
    const props = child(runs[0], "a:rPr");
    const bold = attr(props, "b") === "1" || attr(props, "b") === "true";
    const sz = Number(attr(props, "sz"));
    return {
      text,
      bold,
      sizePt: Number.isFinite(sz) && sz > 0 ? sz / 100 : null,
    };
  });
}

function textFromRun(run: XmlNode): string {
  const t = run["a:t"];
  if (typeof t === "string") return t;
  if (typeof t === "number") return String(t);
  return "";
}

function isTitle(sp: XmlNode): boolean {
  const ph = child(child(child(sp, "p:nvSpPr"), "p:nvPr"), "p:ph");
  const type = attr(ph, "type");
  return type === "title" || type === "ctrTitle";
}

/** Reads a shape's position from its transform. Returns null when the shape has none. */
function boxOf(node: XmlNode, spPrKey: string): Box | null {
  const xfrm = child(child(node, spPrKey), "a:xfrm");
  const off = child(xfrm, "a:off");
  const ext = child(xfrm, "a:ext");
  const x = Number(attr(off, "x"));
  const y = Number(attr(off, "y"));
  const w = Number(attr(ext, "cx"));
  const h = Number(attr(ext, "cy"));
  if (![x, y, w, h].every(Number.isFinite) || w <= 0 || h <= 0) return null;
  return { x, y, w, h };
}

/** Registers an image part once and returns its index, or null if it can't be shown. */
function imageAt(path: string, ctx: BuildContext): number | null {
  const existing = ctx.imageIndex.get(path);
  if (existing !== undefined) return existing;

  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  const mime = MIME_BY_EXT[ext];
  const bytes = ctx.files[path];
  if (!mime || !bytes) return null;
  if (bytes.byteLength > ctx.limits.maxImageBytes) return null;
  if (ctx.images.length >= ctx.limits.maxImages) return null;

  ctx.images.push({ mime, bytes });
  const index = ctx.images.length - 1;
  ctx.imageIndex.set(path, index);
  return index;
}

/** Maps relationship ids to resolved part paths. */
function relationships(
  files: Record<string, Uint8Array>,
  relsPath: string,
  baseDir: string,
): Map<string, string> {
  const map = new Map<string, string>();
  const text = readText(files, relsPath);
  if (text === null) return map;

  const root = child(parse(text), "Relationships");
  for (const rel of children(root, "Relationship")) {
    const id = attr(rel, "Id");
    const target = attr(rel, "Target");
    if (id && target) map.set(id, resolvePath(baseDir, target));
  }
  return map;
}

function parse(text: string): XmlNode {
  return xml.parse(text) as XmlNode;
}

function children(node: XmlNode | undefined, key: string): XmlNode[] {
  const value = node?.[key];
  if (Array.isArray(value)) return value as XmlNode[];
  if (value && typeof value === "object") return [value as XmlNode];
  return [];
}

function child(node: XmlNode | undefined, key: string): XmlNode | undefined {
  return children(node, key)[0];
}

function attr(node: XmlNode | undefined, key: string): string | undefined {
  const value = node?.[`@_${key}`];
  return typeof value === "string" ? value : undefined;
}

function readText(files: Record<string, Uint8Array>, path: string): string | null {
  const bytes = files[path];
  return bytes ? new TextDecoder("utf-8").decode(bytes) : null;
}

function dirname(path: string): string {
  const i = path.lastIndexOf("/");
  return i < 0 ? "" : path.slice(0, i);
}

function basename(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1);
}

/** Resolves a relationship target against the directory of the part that holds it. */
function resolvePath(baseDir: string, target: string): string {
  const parts = baseDir.split("/").filter(Boolean);
  for (const segment of target.split("/")) {
    if (segment === "..") parts.pop();
    else if (segment && segment !== ".") parts.push(segment);
  }
  return parts.join("/");
}
