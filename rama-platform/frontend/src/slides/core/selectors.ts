import { getBoundsOfElements } from './geometry';
import {
  hasTextBody,
  isImageElement,
  isThemeColorToken,
  isThemeFontToken,
  type Color,
  type Deck,
  type ElementAnimation,
  type Fill,
  type Id,
  type Rect,
  type Slide,
  type SlideElement,
  type TextBody,
  type Theme,
} from './types';

/* ───────────── Memo helper ───────────── */

/** Caches by object identity. Safe because decks are immutable (Immer). */
function memoByRef<K extends object, R>(fn: (key: K) => R): (key: K) => R {
  const cache = new WeakMap<K, R>();
  return (key) => {
    if (cache.has(key)) return cache.get(key) as R;
    const value = fn(key);
    cache.set(key, value);
    return value;
  };
}

/* ───────────── Lookup ───────────── */

export const getSlide = (deck: Deck, id: Id): Slide | undefined => deck.slides.find((s) => s.id === id);
export const getSlideIndex = (deck: Deck, id: Id): number => deck.slides.findIndex((s) => s.id === id);

export interface ElementLocation {
  slide: Slide;
  slideIndex: number;
  element: SlideElement;
  elementIndex: number;
}

export function findElement(deck: Deck, elementId: Id): ElementLocation | null {
  for (let slideIndex = 0; slideIndex < deck.slides.length; slideIndex++) {
    const slide = deck.slides[slideIndex]!;
    const elementIndex = slide.elements.findIndex((e) => e.id === elementId);
    if (elementIndex !== -1) return { slide, slideIndex, element: slide.elements[elementIndex]!, elementIndex };
  }
  return null;
}

export const getElement = (slide: Slide, id: Id): SlideElement | undefined =>
  slide.elements.find((e) => e.id === id);

/** Returns the elements for `ids`, preserving z-order. */
export function getElementsByIds(slide: Slide, ids: Iterable<Id>): SlideElement[] {
  const set = ids instanceof Set ? (ids as Set<Id>) : new Set(ids);
  return slide.elements.filter((e) => set.has(e.id));
}

export const getVisibleElements = (slide: Slide): SlideElement[] => slide.elements.filter((e) => !e.hidden);
export const getSelectableElements = (slide: Slide): SlideElement[] =>
  slide.elements.filter((e) => !e.hidden && !e.locked);

/** All members of the groups that `ids` touches, plus `ids` themselves. */
export function expandToGroups(slide: Slide, ids: Iterable<Id>): Set<Id> {
  const out = new Set(ids);
  const groups = new Set<Id>();
  for (const e of slide.elements) if (out.has(e.id) && e.groupId) groups.add(e.groupId);
  for (const e of slide.elements) if (e.groupId && groups.has(e.groupId)) out.add(e.id);
  return out;
}

export function getSelectionBounds(slide: Slide, ids: Iterable<Id>): Rect | null {
  return getBoundsOfElements(getElementsByIds(slide, ids));
}

export const getPresentableSlides = (deck: Deck): Slide[] => deck.slides.filter((s) => !s.hidden);

export function getAdjacentSlideId(deck: Deck, id: Id, offset: 1 | -1): Id | null {
  const i = getSlideIndex(deck, id);
  if (i === -1) return null;
  return deck.slides[i + offset]?.id ?? null;
}

/* ───────────── Z-order ───────────── */

export type ZOrderOp = 'front' | 'back' | 'forward' | 'backward';

/** Pure reorder. Returns a new array; selected ids keep their relative order. */
export function reorderElements(elements: readonly SlideElement[], ids: ReadonlySet<Id>, op: ZOrderOp): SlideElement[] {
  const out = [...elements];
  const sel = (e: SlideElement | undefined) => !!e && ids.has(e.id);

  switch (op) {
    case 'front':
      return [...out.filter((e) => !ids.has(e.id)), ...out.filter((e) => ids.has(e.id))];
    case 'back':
      return [...out.filter((e) => ids.has(e.id)), ...out.filter((e) => !ids.has(e.id))];
    case 'forward':
      for (let i = out.length - 2; i >= 0; i--) {
        if (sel(out[i]) && !sel(out[i + 1])) [out[i], out[i + 1]] = [out[i + 1]!, out[i]!];
      }
      return out;
    case 'backward':
      for (let i = 1; i < out.length; i++) {
        if (sel(out[i]) && !sel(out[i - 1])) [out[i], out[i - 1]] = [out[i - 1]!, out[i]!];
      }
      return out;
  }
}

/* ───────────── Theme resolution ───────────── */

/** "@accent1" -> theme color; anything else passes through untouched. */
export function resolveColor(color: Color, theme: Theme): string {
  if (color.startsWith('@')) {
    const token = color.slice(1);
    if (isThemeColorToken(token)) return theme.colors[token];
  }
  return color;
}

/** "@heading" | "@body" | "@mono" -> theme font stack; otherwise passthrough. */
export function resolveFont(family: string, theme: Theme): string {
  if (family.startsWith('@')) {
    const token = family.slice(1);
    if (isThemeFontToken(token)) return theme.fonts[token];
  }
  return family;
}

/** Converts a Fill to a CSS `background` value. */
export function fillToCss(fill: Fill, theme: Theme, assetUrl?: (id: Id) => string | undefined): string {
  switch (fill.type) {
    case 'none':
      return 'transparent';
    case 'solid':
      return resolveColor(fill.color, theme);
    case 'gradient': {
      const stops = [...fill.stops]
        .sort((a, b) => a.offset - b.offset)
        .map((s) => `${resolveColor(s.color, theme)} ${Math.round(s.offset * 100)}%`)
        .join(', ');
      return fill.kind === 'radial' ? `radial-gradient(circle, ${stops})` : `linear-gradient(${fill.angle}deg, ${stops})`;
    }
    case 'image': {
      const url = assetUrl?.(fill.assetId);
      if (!url) return 'transparent';
      const size = fill.fit === 'stretch' ? '100% 100%' : fill.fit === 'tile' ? 'auto' : fill.fit;
      return `url("${url}") center / ${size} ${fill.fit === 'tile' ? 'repeat' : 'no-repeat'}`;
    }
  }
}

/* ───────────── Text ───────────── */

export const getBodyText = (body: TextBody): string =>
  body.paragraphs.map((p) => p.runs.map((r) => r.text).join('')).join('\n');

export function getElementText(el: SlideElement): string {
  return hasTextBody(el) && el.body ? getBodyText(el.body) : '';
}

export function getSlideTitle(slide: Slide, index: number): string {
  if (slide.name?.trim()) return slide.name.trim();
  let best: { size: number; text: string } | null = null;
  for (const el of slide.elements) {
    if (el.type !== 'text' || el.hidden) continue;
    const text = getBodyText(el.body).trim().split('\n')[0] ?? '';
    if (!text) continue;
    const size = el.body.style.fontSize;
    if (!best || size > best.size) best = { size, text };
  }
  if (!best) return `Slide ${index + 1}`;
  return best.text.length > 60 ? `${best.text.slice(0, 57)}…` : best.text;
}

export const getSlideTitles = memoByRef((deck: Deck) => deck.slides.map((s, i) => getSlideTitle(s, i)));

/* ───────────── Assets ───────────── */

function fillAssetId(fill: Fill | undefined): Id | null {
  return fill && fill.type === 'image' ? fill.assetId : null;
}

export function collectSlideAssetIds(slide: Slide): Id[] {
  const ids: Id[] = [];
  const bg = fillAssetId(slide.background);
  if (bg) ids.push(bg);
  for (const el of slide.elements) {
    if (isImageElement(el)) ids.push(el.assetId);
    else if (el.type === 'text' || el.type === 'shape') {
      const id = fillAssetId(el.fill);
      if (id) ids.push(id);
    }
  }
  return ids;
}

/** assetId -> number of references across the deck (including ids missing from deck.assets). */
export const getAssetUsage = memoByRef((deck: Deck): ReadonlyMap<Id, number> => {
  const usage = new Map<Id, number>();
  for (const slide of deck.slides) {
    for (const id of collectSlideAssetIds(slide)) usage.set(id, (usage.get(id) ?? 0) + 1);
  }
  return usage;
});

export const getUnusedAssetIds = (deck: Deck): Id[] =>
  Object.keys(deck.assets).filter((id) => !getAssetUsage(deck).has(id));

export const getMissingAssetIds = (deck: Deck): Id[] =>
  [...getAssetUsage(deck).keys()].filter((id) => !(id in deck.assets));

/* ───────────── Fonts ───────────── */

const primaryFamily = (stack: string): string =>
  (stack.split(',')[0] ?? '').trim().replace(/^['"]|['"]$/g, '');

/** Every primary font family used by the deck (for preloading and export embedding). */
export const collectFonts = memoByRef((deck: Deck): ReadonlySet<string> => {
  const fonts = new Set<string>([
    primaryFamily(deck.theme.fonts.heading),
    primaryFamily(deck.theme.fonts.body),
  ]);
  const add = (family: string | undefined) => {
    if (family) fonts.add(primaryFamily(resolveFont(family, deck.theme)));
  };
  for (const slide of deck.slides) {
    for (const el of slide.elements) {
      if (!hasTextBody(el) || !el.body) continue;
      add(el.body.style.fontFamily);
      for (const p of el.body.paragraphs) for (const r of p.runs) add(r.fontFamily);
    }
  }
  fonts.delete('');
  return fonts;
});

/* ───────────── Animation ───────────── */

export interface AnimationItem { elementId: Id; animation: ElementAnimation }
/** One click reveals one step; with-previous / after-previous join the current step. */
export interface AnimationStep { items: AnimationItem[] }

export function getAnimationSteps(slide: Slide): AnimationStep[] {
  const animated = slide.elements
    .flatMap((el, index) => (el.animation ? [{ id: el.id, index, animation: el.animation }] : []))
    .sort((a, b) => a.animation.order - b.animation.order || a.index - b.index);

  const steps: AnimationStep[] = [];
  for (const { id, animation } of animated) {
    let current = steps.at(-1);
    if (!current || animation.trigger === 'on-click') {
      current = { items: [] };
      steps.push(current);
    }
    current.items.push({ elementId: id, animation });
  }
  return steps;
}

/** Elements that must start hidden because they animate in. */
export function getInitiallyHiddenIds(slide: Slide): Set<Id> {
  const ids = new Set<Id>();
  for (const el of slide.elements) if (el.animation && !el.animation.exit) ids.add(el.id);
  return ids;
}

/* ───────────── Search & stats ───────────── */

export interface SearchHit {
  slideId: Id;
  slideIndex: number;
  /** null when the match is in the speaker notes */
  elementId: Id | null;
  snippet: string;
}

function snippetAround(text: string, at: number, len: number): string {
  const start = Math.max(0, at - 30);
  const end = Math.min(text.length, at + len + 30);
  return `${start > 0 ? '…' : ''}${text.slice(start, end).replace(/\s+/g, ' ')}${end < text.length ? '…' : ''}`;
}

export function searchDeck(deck: Deck, query: string, opts: { caseSensitive?: boolean; includeNotes?: boolean } = {}): SearchHit[] {
  const q = opts.caseSensitive ? query : query.toLowerCase();
  if (!q.trim()) return [];
  const hits: SearchHit[] = [];
  const test = (text: string): number => (opts.caseSensitive ? text : text.toLowerCase()).indexOf(q);

  deck.slides.forEach((slide, slideIndex) => {
    for (const el of slide.elements) {
      const text = getElementText(el);
      const at = text ? test(text) : -1;
      if (at !== -1) hits.push({ slideId: slide.id, slideIndex, elementId: el.id, snippet: snippetAround(text, at, q.length) });
    }
    if (opts.includeNotes !== false && slide.notes) {
      const at = test(slide.notes);
      if (at !== -1) hits.push({ slideId: slide.id, slideIndex, elementId: null, snippet: snippetAround(slide.notes, at, q.length) });
    }
  });
  return hits;
}

export interface DeckStats {
  slides: number;
  hiddenSlides: number;
  elements: number;
  words: number;
  images: number;
  assets: number;
  notesWords: number;
}

const countWords = (text: string): number => (text.trim() ? text.trim().split(/\s+/).length : 0);

export const getDeckStats = memoByRef((deck: Deck): DeckStats => {
  const stats: DeckStats = {
    slides: deck.slides.length,
    hiddenSlides: 0,
    elements: 0,
    words: 0,
    images: 0,
    assets: Object.keys(deck.assets).length,
    notesWords: 0,
  };
  for (const slide of deck.slides) {
    if (slide.hidden) stats.hiddenSlides++;
    stats.notesWords += countWords(slide.notes);
    for (const el of slide.elements) {
      stats.elements++;
      if (el.type === 'image') stats.images++;
      stats.words += countWords(getElementText(el));
    }
  }
  return stats;
});

export const isSlideEmpty = (slide: Slide): boolean => slide.elements.length === 0;
export const isDeckEmpty = (deck: Deck): boolean => deck.slides.every(isSlideEmpty);
