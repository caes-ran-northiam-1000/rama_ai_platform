import { z } from 'zod-v3';
import {
  createDeckMeta,
  createDeckSettings,
  createId,
  createTextBody,
  DEFAULT_THEME,
  DEFAULT_TRANSITION,
} from './factories';
import { getAssetUsage } from './selectors';
import {
  CURRENT_SCHEMA_VERSION,
  THEME_COLOR_TOKENS,
  type Deck,
  type Id,
  type SlideElement,
} from './types';

/* ───────────── Errors ───────────── */

export interface ValidationIssue {
  path: string;
  message: string;
  code: string;
}

export class DeckValidationError extends Error {
  readonly issues: ValidationIssue[];
  constructor(message: string, issues: ValidationIssue[] = []) {
    super(message);
    this.name = 'DeckValidationError';
    this.issues = issues;
  }
}

/** The file was written by a newer version of the app. */
export class DeckVersionError extends Error {
  readonly fileVersion: number;
  constructor(fileVersion: number) {
    super(`This deck uses schema v${fileVersion}, but this app supports up to v${CURRENT_SCHEMA_VERSION}. Update the app to open it.`);
    this.name = 'DeckVersionError';
    this.fileVersion = fileVersion;
  }
}

export type DeckError = DeckValidationError | DeckVersionError;
export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: DeckError };

/* ───────────── Zod schemas ───────────── */

const id = z.string().min(1).max(128);
const num = z.number().refine((n) => Number.isFinite(n), { message: 'Must be a finite number' });
const color = z.string().min(1).max(256);
const dim = z.number().min(0).max(100_000);

const fillSchema = z.discriminatedUnion('type', [
  z.object({ type: z.literal('none') }),
  z.object({ type: z.literal('solid'), color }),
  z.object({
    type: z.literal('gradient'),
    kind: z.enum(['linear', 'radial']),
    angle: num,
    stops: z.array(z.object({ offset: z.number().min(0).max(1), color })).min(2).max(16),
  }),
  z.object({
    type: z.literal('image'),
    assetId: id,
    fit: z.enum(['cover', 'contain', 'stretch', 'tile']),
    opacity: z.number().min(0).max(1).optional(),
  }),
]);

const strokeSchema = z.object({
  color,
  width: z.number().min(0).max(500),
  style: z.enum(['solid', 'dashed', 'dotted']),
  cap: z.enum(['butt', 'round', 'square']).optional(),
  join: z.enum(['miter', 'round', 'bevel']).optional(),
});

const shadowSchema = z.object({
  x: num, y: num, blur: z.number().min(0).max(1000), spread: num.optional(), color,
});

const marks = {
  bold: z.boolean().optional(),
  italic: z.boolean().optional(),
  underline: z.boolean().optional(),
  strike: z.boolean().optional(),
  superscript: z.boolean().optional(),
  subscript: z.boolean().optional(),
  color: color.optional(),
  highlight: color.optional(),
  fontFamily: z.string().max(300).optional(),
  fontSize: z.number().min(1).max(2000).optional(),
  fontWeight: z.number().int().min(100).max(900).optional(),
  letterSpacing: num.optional(),
  link: z.string().max(2048).optional(),
};

const alignSchema = z.enum(['left', 'center', 'right', 'justify']);

const paragraphSchema = z.object({
  runs: z.array(z.object({ ...marks, text: z.string().max(100_000) })).max(5000),
  align: alignSchema.optional(),
  list: z.enum(['none', 'bullet', 'number']).optional(),
  level: z.number().int().min(0).max(8).optional(),
  lineHeight: z.number().min(0.5).max(5).optional(),
  spaceBefore: num.optional(),
  spaceAfter: num.optional(),
});

const textBodySchema = z.object({
  paragraphs: z.array(paragraphSchema).max(5000),
  style: z.object({
    fontFamily: z.string().min(1).max(300),
    fontSize: z.number().min(1).max(2000),
    fontWeight: z.number().int().min(100).max(900),
    color,
    lineHeight: z.number().min(0.5).max(5),
    letterSpacing: num,
    align: alignSchema,
    verticalAlign: z.enum(['top', 'middle', 'bottom']),
  }),
  autoFit: z.enum(['none', 'shrink', 'grow']),
  padding: z.number().min(0).max(1000),
});

const direction = z.enum(['left', 'right', 'up', 'down']);

const animationSchema = z.object({
  effect: z.enum(['fade', 'fly', 'zoom', 'wipe', 'spin', 'pop']),
  trigger: z.enum(['on-click', 'with-previous', 'after-previous']),
  order: num,
  durationMs: z.number().min(0).max(60_000),
  delayMs: z.number().min(0).max(60_000),
  direction: direction.optional(),
  exit: z.boolean().optional(),
});

const transitionSchema = z.object({
  type: z.enum(['none', 'fade', 'slide', 'push', 'zoom', 'flip']),
  durationMs: z.number().min(0).max(10_000),
  direction: direction.optional(),
});

const baseShape = {
  id,
  name: z.string().max(200).optional(),
  x: num,
  y: num,
  w: dim,
  h: dim,
  rotation: num,
  opacity: z.number().min(0).max(1),
  locked: z.boolean(),
  hidden: z.boolean(),
  flipX: z.boolean().optional(),
  flipY: z.boolean().optional(),
  groupId: id.optional(),
  shadow: shadowSchema.optional(),
  animation: animationSchema.optional(),
  link: z.string().max(2048).optional(),
  altText: z.string().max(1000).optional(),
};

const arrowHead = z.enum(['none', 'arrow', 'triangle', 'circle', 'diamond']);
const radius = z.number().min(0).max(100_000);

const elementSchema = z.discriminatedUnion('type', [
  z.object({
    ...baseShape,
    type: z.literal('text'),
    body: textBodySchema,
    fill: fillSchema,
    stroke: strokeSchema.nullable(),
    cornerRadius: radius,
  }),
  z.object({
    ...baseShape,
    type: z.literal('shape'),
    kind: z.enum([
      'rect', 'round-rect', 'ellipse', 'triangle', 'right-triangle', 'diamond', 'pentagon',
      'hexagon', 'star', 'arrow-right', 'chevron', 'callout', 'heart', 'cross',
    ]),
    fill: fillSchema,
    stroke: strokeSchema.nullable(),
    cornerRadius: radius,
    sides: z.number().int().min(3).max(32).optional(),
    innerRatio: z.number().min(0).max(1).optional(),
    body: textBodySchema.optional(),
  }),
  z.object({
    ...baseShape,
    type: z.literal('image'),
    assetId: id,
    fit: z.enum(['cover', 'contain', 'stretch']),
    crop: z.object({ x: z.number().min(0).max(1), y: z.number().min(0).max(1), w: z.number().min(0).max(1), h: z.number().min(0).max(1) }).optional(),
    cornerRadius: radius,
    stroke: strokeSchema.nullable(),
    filters: z.object({
      brightness: z.number().min(0).max(5).optional(),
      contrast: z.number().min(0).max(5).optional(),
      saturate: z.number().min(0).max(5).optional(),
      grayscale: z.number().min(0).max(1).optional(),
      blur: z.number().min(0).max(200).optional(),
    }).optional(),
  }),
  z.object({
    ...baseShape,
    type: z.literal('line'),
    stroke: strokeSchema,
    startArrow: arrowHead,
    endArrow: arrowHead,
  }),
]);

const slideSchema = z.object({
  id,
  name: z.string().max(200).optional(),
  elements: z.array(elementSchema).max(3000),
  background: fillSchema,
  notes: z.string().max(100_000),
  transition: transitionSchema,
  hidden: z.boolean(),
  autoAdvanceMs: z.number().min(0).max(3_600_000).nullable(),
});

const themeSchema = z.object({
  id,
  name: z.string().max(200),
  colors: z.object(Object.fromEntries(THEME_COLOR_TOKENS.map((t) => [t, color])) as Record<(typeof THEME_COLOR_TOKENS)[number], typeof color>),
  fonts: z.object({ heading: z.string().max(300), body: z.string().max(300), mono: z.string().max(300) }),
});

const assetSchema = z.object({
  id,
  name: z.string().max(500),
  mime: z.string().max(200),
  bytes: z.number().min(0),
  width: z.number().min(0).optional(),
  height: z.number().min(0).optional(),
  createdAt: num,
});

export const deckSchema = z.object({
  id,
  schemaVersion: z.literal(CURRENT_SCHEMA_VERSION),
  title: z.string().max(500),
  createdAt: num,
  updatedAt: num,
  size: z.object({ w: z.number().positive().max(100_000), h: z.number().positive().max(100_000) }),
  theme: themeSchema,
  slides: z.array(slideSchema).max(5000),
  assets: z.record(z.string(), assetSchema),
  settings: z.object({
    loop: z.boolean(),
    showSlideNumbers: z.boolean(),
    showProgressBar: z.boolean(),
    defaultTransition: transitionSchema,
  }),
  meta: z.object({
    author: z.string().max(500),
    description: z.string().max(5000),
    tags: z.array(z.string().max(100)).max(100),
    language: z.string().max(35),
  }),
});

export { elementSchema, slideSchema, themeSchema };

/* ───────────── Migrations ───────────── */

type Json = Record<string, unknown>;
const isRecord = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v);
const toNum = (v: unknown, fallback: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
const toStr = (v: unknown, fallback: string): string => (typeof v === 'string' ? v : fallback);
const toArr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);

function legacyFill(v: unknown): unknown {
  if (typeof v === 'string') return { type: 'solid', color: v };
  if (isRecord(v)) return v;
  return { type: 'none' };
}

/** v1 -> v2: flat width/height, string backgrounds, element defaults. */
function v1ToV2(deck: Json): Json {
  return {
    ...deck,
    slides: toArr(deck.slides).map((s) => {
      const slide = isRecord(s) ? s : {};
      return {
        ...slide,
        id: toStr(slide.id, createId()),
        background: slide.background === undefined ? { type: 'solid', color: '#ffffff' } : legacyFill(slide.background),
        elements: toArr(slide.elements).filter(isRecord).map((el) => {
          const { width, height, ...rest } = el;
          return {
            locked: false,
            hidden: false,
            opacity: 1,
            rotation: 0,
            ...rest,
            id: toStr(el.id, createId()),
            w: toNum(el.w, toNum(width, 100)),
            h: toNum(el.h, toNum(height, 100)),
          };
        }),
      };
    }),
  };
}

/** v2 -> v3: rich text bodies, strokes, transitions, theme, settings, assets. */
function v2ToV3(deck: Json): Json {
  const now = Date.now();
  return {
    ...deck,
    id: toStr(deck.id, createId()),
    title: toStr(deck.title, 'Untitled presentation'),
    createdAt: toNum(deck.createdAt, now),
    updatedAt: toNum(deck.updatedAt, now),
    size: isRecord(deck.size) ? deck.size : { w: 1920, h: 1080 },
    theme: isRecord(deck.theme) ? deck.theme : DEFAULT_THEME,
    assets: isRecord(deck.assets) ? deck.assets : {},
    settings: isRecord(deck.settings) ? deck.settings : createDeckSettings(),
    meta: isRecord(deck.meta) ? deck.meta : createDeckMeta(),
    slides: toArr(deck.slides).filter(isRecord).map((slide) => ({
      ...slide,
      notes: toStr(slide.notes, ''),
      transition: isRecord(slide.transition) ? slide.transition : { ...DEFAULT_TRANSITION },
      hidden: slide.hidden === true,
      autoAdvanceMs: typeof slide.autoAdvanceMs === 'number' ? slide.autoAdvanceMs : null,
      elements: toArr(slide.elements).filter(isRecord).map((el): Json => {
        if (el.type === 'text' && typeof el.text === 'string') {
          const { text, fontSize, fontFamily, color: textColor, align, bold, ...rest } = el;
          return {
            ...rest,
            body: createTextBody(text, {
              ...(typeof fontSize === 'number' && { fontSize }),
              ...(typeof fontFamily === 'string' && { fontFamily }),
              ...(typeof textColor === 'string' && { color: textColor }),
              ...(typeof align === 'string' && { align: align as 'left' }),
              ...(bold === true && { fontWeight: 700 }),
            }),
            fill: { type: 'none' },
            stroke: null,
            cornerRadius: 0,
          };
        }
        if (el.type === 'shape') {
          const { strokeWidth, ...rest } = el;
          const stroke = typeof el.stroke === 'string'
            ? { color: el.stroke, width: toNum(strokeWidth, 1), style: 'solid' }
            : isRecord(el.stroke) ? el.stroke : null;
          return { kind: 'rect', cornerRadius: 0, ...rest, fill: legacyFill(el.fill), stroke };
        }
        if (el.type === 'image') {
          return { fit: 'cover', cornerRadius: 0, stroke: null, ...el };
        }
        return el;
      }),
    })),
  };
}

const MIGRATIONS: Record<number, (deck: Json) => Json> = { 1: v1ToV2, 2: v2ToV3 };

/** Upgrades any supported older deck to the current shape. Unversioned input is treated as v1. */
export function migrateDeck(raw: unknown): Json {
  if (!isRecord(raw)) throw new DeckValidationError('Deck must be a JSON object.');
  let doc = raw;
  let version = typeof doc.schemaVersion === 'number' ? doc.schemaVersion : 1;
  if (version > CURRENT_SCHEMA_VERSION) throw new DeckVersionError(version);
  while (version < CURRENT_SCHEMA_VERSION) {
    const step = MIGRATIONS[version];
    if (!step) throw new DeckValidationError(`No migration available from schema v${version}.`);
    doc = step(doc);
    version += 1;
    doc = { ...doc, schemaVersion: version };
  }
  return doc;
}

/* ───────────── Parsing ───────────── */

function toIssues(error: z.ZodError): ValidationIssue[] {
  return error.issues.map((i) => ({
    path: i.path.map(String).join('.'),
    message: i.message,
    code: String(i.code),
  }));
}

function summarize(issues: ValidationIssue[]): string {
  const first = issues[0];
  const more = issues.length > 1 ? ` (+${issues.length - 1} more)` : '';
  return first ? `Invalid deck at "${first.path || 'root'}": ${first.message}${more}` : 'Invalid deck.';
}

/** Migrates, validates and strips unknown keys. Never throws. */
export function safeParseDeck(input: unknown): ParseResult<Deck> {
  let migrated: Json;
  try {
    migrated = migrateDeck(input);
  } catch (e) {
    if (e instanceof DeckValidationError || e instanceof DeckVersionError) return { ok: false, error: e };
    return { ok: false, error: new DeckValidationError(e instanceof Error ? e.message : 'Migration failed.') };
  }
  const parsed = deckSchema.safeParse(migrated);
  if (!parsed.success) {
    const issues = toIssues(parsed.error);
    return { ok: false, error: new DeckValidationError(summarize(issues), issues) };
  }
  // The zod schema mirrors the Deck interface 1:1; the cast bridges inferred vs declared optionality.
  return { ok: true, value: parsed.data as unknown as Deck };
}

export function parseDeck(input: unknown): Deck {
  const result = safeParseDeck(input);
  if (!result.ok) throw result.error;
  return result.value;
}

export function safeParseElement(input: unknown): ParseResult<SlideElement> {
  const parsed = elementSchema.safeParse(input);
  if (!parsed.success) {
    const issues = toIssues(parsed.error);
    return { ok: false, error: new DeckValidationError(summarize(issues), issues) };
  }
  return { ok: true, value: parsed.data as unknown as SlideElement };
}

/* ───────────── Integrity ───────────── */

export interface IntegrityIssue {
  code: 'duplicate-id' | 'missing-asset';
  message: string;
  id: Id;
}

/** Structural checks that zod can't express: deck-wide unique ids and dangling asset references. */
export function checkDeckIntegrity(deck: Deck): IntegrityIssue[] {
  const issues: IntegrityIssue[] = [];
  const seen = new Set<Id>();
  const note = (id: Id) => {
    if (seen.has(id)) issues.push({ code: 'duplicate-id', id, message: `Duplicate id "${id}".` });
    seen.add(id);
  };
  for (const slide of deck.slides) {
    note(slide.id);
    for (const el of slide.elements) note(el.id);
  }
  for (const assetId of getAssetUsage(deck).keys()) {
    if (!(assetId in deck.assets)) issues.push({ code: 'missing-asset', id: assetId, message: `Asset "${assetId}" is referenced but missing.` });
  }
  return issues;
}

/** Regenerates duplicate ids. Pure: returns a new deck. */
export function repairDeck(deck: Deck): Deck {
  const seen = new Set<Id>();
  const unique = (current: Id): Id => {
    if (!seen.has(current)) {
      seen.add(current);
      return current;
    }
    let next = createId();
    while (seen.has(next)) next = createId();
    seen.add(next);
    return next;
  };
  return {
    ...deck,
    slides: deck.slides.map((s) => ({
      ...s,
      id: unique(s.id),
      elements: s.elements.map((e) => ({ ...e, id: unique(e.id) })),
    })),
  };
}

/* ───────────── File format ───────────── */

export const DECK_FILE_FORMAT = 'slides-deck' as const;

export interface EmbeddedAsset { mime: string; dataUrl: string }

export interface DeckFile {
  format: typeof DECK_FILE_FORMAT;
  schemaVersion: number;
  exportedAt: number;
  deck: Deck;
  /** Optional binary payloads so a .deck file is fully self-contained */
  embeddedAssets?: Record<Id, EmbeddedAsset>;
}

export function serializeDeck(
  deck: Deck,
  options: { pretty?: boolean; embeddedAssets?: Record<Id, EmbeddedAsset> } = {},
): string {
  const file: DeckFile = {
    format: DECK_FILE_FORMAT,
    schemaVersion: CURRENT_SCHEMA_VERSION,
    exportedAt: Date.now(),
    deck,
    ...(options.embeddedAssets && { embeddedAssets: options.embeddedAssets }),
  };
  return JSON.stringify(file, null, options.pretty ? 2 : undefined);
}

/** Accepts a wrapped .deck file or a bare deck JSON. Migrates and validates. */
export function deserializeDeckFile(text: string): { deck: Deck; embeddedAssets: Record<Id, EmbeddedAsset> } {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new DeckValidationError('File is not valid JSON.');
  }
  const wrapped = isRecord(raw) && raw.format === DECK_FILE_FORMAT;
  const deck = parseDeck(wrapped ? (raw as Json).deck : raw);

  const embeddedAssets: Record<Id, EmbeddedAsset> = {};
  if (wrapped && isRecord((raw as Json).embeddedAssets)) {
    for (const [key, v] of Object.entries((raw as Json).embeddedAssets as Json)) {
      if (isRecord(v) && typeof v.mime === 'string' && typeof v.dataUrl === 'string' && v.dataUrl.startsWith('data:')) {
        embeddedAssets[key] = { mime: v.mime, dataUrl: v.dataUrl };
      }
    }
  }
  return { deck, embeddedAssets };
}

export const deserializeDeck = (text: string): Deck => deserializeDeckFile(text).deck;
