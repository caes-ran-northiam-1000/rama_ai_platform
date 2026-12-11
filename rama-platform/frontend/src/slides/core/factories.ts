import {
  CURRENT_SCHEMA_VERSION,
  type AssetMeta,
  type Deck,
  type DeckMeta,
  type DeckSettings,
  type Fill,
  type Id,
  type ImageElement,
  type LineElement,
  type Paragraph,
  type Point,
  type ShapeElement,
  type Size,
  type Slide,
  type SlideElement,
  type SlideTransition,
  type TextBody,
  type TextElement,
  type TextStyle,
  type Theme,
} from './types';

/* ───────────── Ids & helpers ───────────── */

export function createId(): Id {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === 'function') return c.randomUUID();
  return `id-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** Drops keys whose value is undefined so they can't overwrite defaults when spread. */
function compact<T extends object>(obj: T): T {
  return Object.fromEntries(Object.entries(obj).filter(([, v]) => v !== undefined)) as T;
}

/* ───────────── Presets ───────────── */

export const SLIDE_SIZES = {
  '16:9': { w: 1920, h: 1080 },
  '16:10': { w: 1920, h: 1200 },
  '4:3': { w: 1440, h: 1080 },
  '1:1': { w: 1080, h: 1080 },
  'a4-landscape': { w: 1754, h: 1240 },
  'portrait-9:16': { w: 1080, h: 1920 },
} as const satisfies Record<string, Size>;
export type SlideSizePreset = keyof typeof SLIDE_SIZES;

const SYSTEM_STACK = "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";

export const DEFAULT_THEME: Theme = {
  id: 'default-light',
  name: 'Default Light',
  colors: {
    background: '#ffffff',
    surface: '#f1f5f9',
    text: '#0f172a',
    mutedText: '#64748b',
    accent1: '#4f46e5',
    accent2: '#0ea5e9',
    accent3: '#10b981',
    accent4: '#f59e0b',
    accent5: '#ef4444',
    accent6: '#a855f7',
  },
  fonts: {
    heading: SYSTEM_STACK,
    body: SYSTEM_STACK,
    mono: "ui-monospace, 'SF Mono', Menlo, Consolas, monospace",
  },
};

export const DEFAULT_TRANSITION: SlideTransition = { type: 'none', durationMs: 400 };

export function createDeckSettings(): DeckSettings {
  return {
    loop: false,
    showSlideNumbers: false,
    showProgressBar: false,
    defaultTransition: { ...DEFAULT_TRANSITION },
  };
}

export function createDeckMeta(): DeckMeta {
  return { author: '', description: '', tags: [], language: 'en' };
}

/* ───────────── Text ───────────── */

export function createTextStyle(overrides: Partial<TextStyle> = {}): TextStyle {
  return {
    fontFamily: '@body',
    fontSize: 48,
    fontWeight: 400,
    color: '@text',
    lineHeight: 1.25,
    letterSpacing: 0,
    align: 'left',
    verticalAlign: 'top',
    ...compact(overrides),
  };
}

export function createParagraphs(text: string): Paragraph[] {
  const lines = text.split(/\r?\n/);
  return lines.map((line) => ({ runs: line === '' ? [] : [{ text: line }] }));
}

export function createTextBody(
  text: string | Paragraph[] = '',
  style: Partial<TextStyle> = {},
  extras: Partial<Omit<TextBody, 'paragraphs' | 'style'>> = {},
): TextBody {
  return {
    paragraphs: typeof text === 'string' ? createParagraphs(text) : text,
    style: createTextStyle(style),
    autoFit: 'none',
    padding: 8,
    ...compact(extras),
  };
}

/* ───────────── Elements ───────────── */

type ElementOptions<T extends SlideElement, Extra = object> =
  Partial<Omit<T, 'type'>> & Extra;

export type TextOptions = ElementOptions<TextElement, { text?: string; style?: Partial<TextStyle> }>;
export type ShapeOptions = ElementOptions<ShapeElement> & { text?: string; style?: Partial<TextStyle> };
export type ImageOptions = ElementOptions<ImageElement> & { assetId: Id };
export type LineOptions = ElementOptions<LineElement>;

export const NO_FILL: Fill = { type: 'none' };
export const solid = (color: string): Fill => ({ type: 'solid', color });

export function createText(opts: TextOptions = {}): TextElement {
  const { text = '', style, body, ...rest } = opts;
  return {
    id: createId(),
    x: 160, y: 160, w: 640, h: 120,
    rotation: 0, opacity: 1, locked: false, hidden: false,
    fill: NO_FILL,
    stroke: null,
    cornerRadius: 0,
    ...compact(rest),
    type: 'text',
    body: body ?? createTextBody(text, style),
  };
}

export function createShape(opts: Partial<ShapeOptions> = {}): ShapeElement {
  const { text, style, body, ...rest } = opts;
  const textBody =
    body ?? (text !== undefined ? createTextBody(text, { align: 'center', verticalAlign: 'middle', color: '#ffffff', ...style }) : undefined);
  return {
    id: createId(),
    x: 200, y: 200, w: 320, h: 220,
    rotation: 0, opacity: 1, locked: false, hidden: false,
    kind: 'rect',
    fill: solid('@accent1'),
    stroke: null,
    cornerRadius: 0,
    ...compact(rest),
    type: 'shape',
    ...(textBody ? { body: textBody } : {}),
  };
}

export function createImage(opts: ImageOptions): ImageElement {
  return {
    id: createId(),
    x: 200, y: 200, w: 640, h: 400,
    rotation: 0, opacity: 1, locked: false, hidden: false,
    fit: 'cover',
    cornerRadius: 0,
    stroke: null,
    ...compact(opts),
    type: 'image',
  };
}

export function createLine(opts: LineOptions = {}): LineElement {
  return {
    id: createId(),
    x: 200, y: 200, w: 400, h: 0,
    rotation: 0, opacity: 1, locked: false, hidden: false,
    stroke: { color: '@text', width: 4, style: 'solid', cap: 'round' },
    startArrow: 'none',
    endArrow: 'none',
    ...compact(opts),
    type: 'line',
  };
}

/* ───────────── Cloning ───────────── */

/** Deep-copies one element under a fresh id. */
export function cloneElement<T extends SlideElement>(el: T, offset: Point = { x: 0, y: 0 }): T {
  const copy = structuredClone(el);
  copy.id = createId();
  copy.x += offset.x;
  copy.y += offset.y;
  return copy;
}

/** Clones many elements, keeping their group relationships intact under new group ids. */
export function cloneElements<T extends SlideElement>(
  elements: readonly T[],
  offset: Point = { x: 0, y: 0 },
): T[] {
  const groupMap = new Map<Id, Id>();
  return elements.map((el) => {
    const copy = cloneElement(el, offset);
    if (el.groupId) {
      let next = groupMap.get(el.groupId);
      if (!next) {
        next = createId();
        groupMap.set(el.groupId, next);
      }
      copy.groupId = next;
    }
    return copy;
  });
}

export function cloneSlide(slide: Slide): Slide {
  const copy = structuredClone(slide);
  copy.id = createId();
  copy.elements = cloneElements(slide.elements);
  return copy;
}

/* ───────────── Slides & templates ───────────── */

export function createSlide(opts: Partial<Slide> = {}): Slide {
  return {
    id: createId(),
    elements: [],
    background: solid('@background'),
    notes: '',
    transition: { ...DEFAULT_TRANSITION },
    hidden: false,
    autoAdvanceMs: null,
    ...compact(opts),
  };
}

export type SlideTemplate = 'blank' | 'title' | 'title-content' | 'two-column' | 'section';

export const SLIDE_TEMPLATES: readonly { id: SlideTemplate; label: string }[] = [
  { id: 'blank', label: 'Blank' },
  { id: 'title', label: 'Title' },
  { id: 'title-content', label: 'Title and content' },
  { id: 'two-column', label: 'Two columns' },
  { id: 'section', label: 'Section header' },
];

function bullets(lines: string[]): Paragraph[] {
  return lines.map((text) => ({ runs: [{ text }], list: 'bullet' as const }));
}

export function createSlideFromTemplate(template: SlideTemplate, size: Size): Slide {
  const { w, h } = size;
  const m = Math.round(w * 0.07);
  const inner = w - m * 2;
  const heading = (y: number, text: string, fontSize: number, extra: Partial<TextOptions> = {}) =>
    createText({
      x: m, y, w: inner, h: Math.round(fontSize * 1.6), text, name: 'Title',
      style: { fontFamily: '@heading', fontSize, fontWeight: 700 },
      ...extra,
    });

  switch (template) {
    case 'title':
      return createSlide({
        elements: [
          heading(Math.round(h * 0.3), 'Presentation title', Math.round(h * 0.11), {
            style: { fontFamily: '@heading', fontSize: Math.round(h * 0.11), fontWeight: 800, align: 'center', verticalAlign: 'bottom' },
          }),
          createText({
            x: m, y: Math.round(h * 0.56), w: inner, h: Math.round(h * 0.1),
            text: 'Subtitle or author', name: 'Subtitle',
            style: { fontSize: Math.round(h * 0.045), color: '@mutedText', align: 'center' },
          }),
        ],
      });

    case 'title-content':
      return createSlide({
        elements: [
          heading(Math.round(h * 0.07), 'Slide title', Math.round(h * 0.075)),
          createText({
            x: m, y: Math.round(h * 0.28), w: inner, h: Math.round(h * 0.62), name: 'Content',
            body: createTextBody(bullets(['First point', 'Second point', 'Third point']), { fontSize: Math.round(h * 0.052), lineHeight: 1.5 }),
          }),
        ],
      });

    case 'two-column': {
      const gap = Math.round(w * 0.04);
      const colW = Math.round((inner - gap) / 2);
      const col = (x: number, name: string) =>
        createText({
          x, y: Math.round(h * 0.28), w: colW, h: Math.round(h * 0.62), name,
          body: createTextBody(bullets(['Point one', 'Point two']), { fontSize: Math.round(h * 0.048), lineHeight: 1.5 }),
        });
      return createSlide({
        elements: [heading(Math.round(h * 0.07), 'Slide title', Math.round(h * 0.075)), col(m, 'Left'), col(m + colW + gap, 'Right')],
      });
    }

    case 'section':
      return createSlide({
        background: solid('@surface'),
        elements: [
          createShape({ x: m, y: Math.round(h * 0.4), w: Math.round(w * 0.08), h: 10, fill: solid('@accent1'), name: 'Accent bar' }),
          heading(Math.round(h * 0.45), 'Section title', Math.round(h * 0.1)),
        ],
      });

    case 'blank':
    default:
      return createSlide();
  }
}

/* ───────────── Assets & decks ───────────── */

export function createAssetMeta(
  input: Pick<AssetMeta, 'name' | 'mime' | 'bytes'> & Partial<Pick<AssetMeta, 'id' | 'width' | 'height'>>,
): AssetMeta {
  return { id: createId(), createdAt: Date.now(), ...compact(input) };
}

export interface CreateDeckOptions {
  id?: Id;
  title?: string;
  size?: Size;
  theme?: Theme;
  /** First slide layout. Pass null for a deck with no slides. */
  template?: SlideTemplate | null;
}

export function createDeck(opts: CreateDeckOptions = {}): Deck {
  const size = opts.size ?? { ...SLIDE_SIZES['16:9'] };
  const now = Date.now();
  const template = opts.template === undefined ? 'title' : opts.template;
  return {
    id: opts.id ?? createId(),
    schemaVersion: CURRENT_SCHEMA_VERSION,
    title: opts.title ?? 'Untitled presentation',
    createdAt: now,
    updatedAt: now,
    size,
    theme: structuredClone(opts.theme ?? DEFAULT_THEME),
    slides: template ? [createSlideFromTemplate(template, size)] : [],
    assets: {},
    settings: createDeckSettings(),
    meta: createDeckMeta(),
  };
}

/** Returns the deck with a fresh updatedAt. Pure: does not mutate. */
export function touchDeck(deck: Deck, now = Date.now()): Deck {
  return { ...deck, updatedAt: now };
}
