/* Core domain types. Pure TypeScript, serializable JSON only. */

export type Id = string;

export interface Point { x: number; y: number }
export interface Size { w: number; h: number }
export interface Rect extends Point, Size {}

/** Bump when the Deck shape changes, then add a migration in schema.ts. */
export const CURRENT_SCHEMA_VERSION = 3;

/* ───────────── Theme ───────────── */

export const THEME_COLOR_TOKENS = [
  'background', 'surface', 'text', 'mutedText',
  'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6',
] as const;
export type ThemeColorToken = (typeof THEME_COLOR_TOKENS)[number];

export const THEME_FONT_TOKENS = ['heading', 'body', 'mono'] as const;
export type ThemeFontToken = (typeof THEME_FONT_TOKENS)[number];

export const isThemeColorToken = (value: string): value is ThemeColorToken =>
  (THEME_COLOR_TOKENS as readonly string[]).includes(value);
export const isThemeFontToken = (value: string): value is ThemeFontToken =>
  (THEME_FONT_TOKENS as readonly string[]).includes(value);

/** Any CSS color, or a theme reference such as "@accent1". */
export type Color = string;
export type ThemeColors = Record<ThemeColorToken, Color>;
export type ThemeFonts = Record<ThemeFontToken, string>;

export interface Theme {
  id: Id;
  name: string;
  colors: ThemeColors;
  fonts: ThemeFonts;
}

/* ───────────── Paint ───────────── */

export interface GradientStop { offset: number; color: Color }

export type Fill =
  | { type: 'none' }
  | { type: 'solid'; color: Color }
  /** angle uses the CSS convention: 0deg = to top, 90deg = to right */
  | { type: 'gradient'; kind: 'linear' | 'radial'; angle: number; stops: GradientStop[] }
  | { type: 'image'; assetId: Id; fit: 'cover' | 'contain' | 'stretch' | 'tile'; opacity?: number };

export interface Stroke {
  color: Color;
  width: number;
  style: 'solid' | 'dashed' | 'dotted';
  cap?: 'butt' | 'round' | 'square';
  join?: 'miter' | 'round' | 'bevel';
}

export interface Shadow {
  x: number;
  y: number;
  blur: number;
  spread?: number;
  color: Color;
}

/* ───────────── Rich text ───────────── */

export type TextAlign = 'left' | 'center' | 'right' | 'justify';
export type VerticalAlign = 'top' | 'middle' | 'bottom';
export type ListType = 'none' | 'bullet' | 'number';

export interface TextMarks {
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  strike?: boolean;
  superscript?: boolean;
  subscript?: boolean;
  color?: Color;
  highlight?: Color;
  /** CSS family, or "@heading" | "@body" | "@mono" */
  fontFamily?: string;
  fontSize?: number;
  fontWeight?: number;
  letterSpacing?: number;
  link?: string;
}

export interface TextRun extends TextMarks { text: string }

export interface Paragraph {
  runs: TextRun[];
  align?: TextAlign;
  list?: ListType;
  level?: number;
  lineHeight?: number;
  spaceBefore?: number;
  spaceAfter?: number;
}

export interface TextStyle {
  fontFamily: string;
  fontSize: number;
  fontWeight: number;
  color: Color;
  lineHeight: number;
  letterSpacing: number;
  align: TextAlign;
  verticalAlign: VerticalAlign;
}

export interface TextBody {
  paragraphs: Paragraph[];
  style: TextStyle;
  autoFit: 'none' | 'shrink' | 'grow';
  padding: number;
}

/* ───────────── Motion ───────────── */

export type Direction = 'left' | 'right' | 'up' | 'down';

export type AnimationEffect = 'fade' | 'fly' | 'zoom' | 'wipe' | 'spin' | 'pop';
export type AnimationTrigger = 'on-click' | 'with-previous' | 'after-previous';

export interface ElementAnimation {
  effect: AnimationEffect;
  trigger: AnimationTrigger;
  /** Sort key within the slide. Ties fall back to z-order. */
  order: number;
  durationMs: number;
  delayMs: number;
  direction?: Direction;
  /** true = element leaves instead of entering */
  exit?: boolean;
}

export type TransitionType = 'none' | 'fade' | 'slide' | 'push' | 'zoom' | 'flip';

export interface SlideTransition {
  type: TransitionType;
  durationMs: number;
  direction?: Direction;
}

/* ───────────── Elements ───────────── */

export interface BaseElement {
  id: Id;
  name?: string;
  x: number;
  y: number;
  w: number;
  h: number;
  /** Degrees, clockwise, around the element center */
  rotation: number;
  opacity: number;
  locked: boolean;
  hidden: boolean;
  flipX?: boolean;
  flipY?: boolean;
  groupId?: Id;
  shadow?: Shadow;
  animation?: ElementAnimation;
  link?: string;
  altText?: string;
}

export interface TextElement extends BaseElement {
  type: 'text';
  body: TextBody;
  fill: Fill;
  stroke: Stroke | null;
  cornerRadius: number;
}

export type ShapeKind =
  | 'rect' | 'round-rect' | 'ellipse' | 'triangle' | 'right-triangle'
  | 'diamond' | 'pentagon' | 'hexagon' | 'star' | 'arrow-right'
  | 'chevron' | 'callout' | 'heart' | 'cross';

export interface ShapeElement extends BaseElement {
  type: 'shape';
  kind: ShapeKind;
  fill: Fill;
  stroke: Stroke | null;
  cornerRadius: number;
  /** star points */
  sides?: number;
  /** star inner radius / outer radius, 0..1 */
  innerRatio?: number;
  body?: TextBody;
}

export interface ImageFilters {
  brightness?: number;
  contrast?: number;
  saturate?: number;
  grayscale?: number;
  blur?: number;
}

export interface ImageElement extends BaseElement {
  type: 'image';
  assetId: Id;
  fit: 'cover' | 'contain' | 'stretch';
  /** Normalized crop rectangle (0..1) inside the source image */
  crop?: Rect;
  cornerRadius: number;
  stroke: Stroke | null;
  filters?: ImageFilters;
}

export type ArrowHead = 'none' | 'arrow' | 'triangle' | 'circle' | 'diamond';

/** Line runs from the box's top-left to bottom-right; use flipX/flipY for other diagonals. */
export interface LineElement extends BaseElement {
  type: 'line';
  stroke: Stroke;
  startArrow: ArrowHead;
  endArrow: ArrowHead;
}

export type SlideElement = TextElement | ShapeElement | ImageElement | LineElement;
export type ElementType = SlideElement['type'];
export type ElementOf<T extends ElementType> = Extract<SlideElement, { type: T }>;

/** Distributes over the union so each element type keeps its own patchable fields. */
export type ElementPatch<T extends SlideElement = SlideElement> = T extends SlideElement
  ? Partial<Omit<T, 'id' | 'type'>>
  : never;

export const isTextElement = (e: SlideElement): e is TextElement => e.type === 'text';
export const isShapeElement = (e: SlideElement): e is ShapeElement => e.type === 'shape';
export const isImageElement = (e: SlideElement): e is ImageElement => e.type === 'image';
export const isLineElement = (e: SlideElement): e is LineElement => e.type === 'line';
export const hasTextBody = (e: SlideElement): e is TextElement | ShapeElement =>
  e.type === 'text' || (e.type === 'shape' && !!e.body);

/* ───────────── Slide & Deck ───────────── */

export interface Slide {
  id: Id;
  name?: string;
  /** Array order = z-order (last is on top) */
  elements: SlideElement[];
  background: Fill;
  notes: string;
  transition: SlideTransition;
  /** Skipped in presentation mode */
  hidden: boolean;
  /** Auto-advance after N ms in presentation mode, or null */
  autoAdvanceMs: number | null;
}

/** Metadata only. Binary data lives in the storage adapter. */
export interface AssetMeta {
  id: Id;
  name: string;
  mime: string;
  bytes: number;
  width?: number;
  height?: number;
  createdAt: number;
}

export interface DeckSettings {
  loop: boolean;
  showSlideNumbers: boolean;
  showProgressBar: boolean;
  defaultTransition: SlideTransition;
}

export interface DeckMeta {
  author: string;
  description: string;
  tags: string[];
  language: string;
}

export interface Deck {
  id: Id;
  schemaVersion: number;
  title: string;
  createdAt: number;
  updatedAt: number;
  /** Logical canvas size in px (default 1920x1080) */
  size: Size;
  theme: Theme;
  slides: Slide[];
  assets: Record<Id, AssetMeta>;
  settings: DeckSettings;
  meta: DeckMeta;
}

export interface DeckSummary {
  id: Id;
  title: string;
  createdAt: number;
  updatedAt: number;
  slideCount: number;
  /** data: URL of a small preview, if the adapter stores one */
  thumbnail?: string;
}
