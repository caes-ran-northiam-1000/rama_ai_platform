import type { Id, Point, Rect, Size } from './types';

/* ───────────── Scalars ───────────── */

export const EPSILON = 1e-6;

export const clamp = (v: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, v));
export const roundTo = (v: number, step = 1): number =>
  step === 0 ? v : Math.round(v / step) * step;
export const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;
export const nearlyEqual = (a: number, b: number, eps = EPSILON): boolean => Math.abs(a - b) <= eps;

export const degToRad = (deg: number): number => (deg * Math.PI) / 180;
export const radToDeg = (rad: number): number => (rad * 180) / Math.PI;
/** Wraps to [0, 360) */
export const normalizeAngle = (deg: number): number => ((deg % 360) + 360) % 360;
/** Signed shortest rotation from -> to, in (-180, 180] */
export function shortestAngleDelta(from: number, to: number): number {
  const d = normalizeAngle(to - from);
  return d > 180 ? d - 360 : d;
}

/* ───────────── Points & rects ───────────── */

/** Any box with a rotation: every SlideElement satisfies this. */
export interface Transformable extends Rect { rotation: number }

const ORIGIN: Point = { x: 0, y: 0 };

/** Rotates clockwise on screen (y down), matching CSS rotate(). */
export function rotatePoint(p: Point, origin: Point, deg: number): Point {
  if (deg === 0) return { x: p.x, y: p.y };
  const r = degToRad(deg);
  const cos = Math.cos(r);
  const sin = Math.sin(r);
  const dx = p.x - origin.x;
  const dy = p.y - origin.y;
  return { x: origin.x + dx * cos - dy * sin, y: origin.y + dx * sin + dy * cos };
}

export const rectCenter = (r: Rect): Point => ({ x: r.x + r.w / 2, y: r.y + r.h / 2 });
export const rectFromCenter = (c: Point, w: number, h: number): Rect => ({
  x: c.x - w / 2, y: c.y - h / 2, w, h,
});
export const translateRect = (r: Rect, dx: number, dy: number): Rect => ({ ...r, x: r.x + dx, y: r.y + dy });
export const expandRect = (r: Rect, amount: number): Rect => ({
  x: r.x - amount, y: r.y - amount, w: r.w + amount * 2, h: r.h + amount * 2,
});

/** Rect spanning two arbitrary points (marquee drag in any direction). */
export function normalizeRect(a: Point, b: Point): Rect {
  return { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) };
}

/** Corners in order: top-left, top-right, bottom-right, bottom-left (after rotation). */
export function getCorners(rect: Rect, rotation = 0): [Point, Point, Point, Point] {
  const c = rectCenter(rect);
  const pts: [Point, Point, Point, Point] = [
    { x: rect.x, y: rect.y },
    { x: rect.x + rect.w, y: rect.y },
    { x: rect.x + rect.w, y: rect.y + rect.h },
    { x: rect.x, y: rect.y + rect.h },
  ];
  return pts.map((p) => rotatePoint(p, c, rotation)) as [Point, Point, Point, Point];
}

/** Axis-aligned bounding box of a rotated rect. */
export function getRotatedBounds(rect: Rect, rotation = 0): Rect {
  if (nearlyEqual(normalizeAngle(rotation), 0)) return { x: rect.x, y: rect.y, w: rect.w, h: rect.h };
  const xs = getCorners(rect, rotation).map((p) => p.x);
  const ys = getCorners(rect, rotation).map((p) => p.y);
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
}

export const getElementBounds = (el: Transformable): Rect => getRotatedBounds(el, el.rotation);

export function unionRects(rects: readonly Rect[]): Rect | null {
  if (rects.length === 0) return null;
  let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
  for (const r of rects) {
    x1 = Math.min(x1, r.x);
    y1 = Math.min(y1, r.y);
    x2 = Math.max(x2, r.x + r.w);
    y2 = Math.max(y2, r.y + r.h);
  }
  return { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
}

export const getBoundsOfElements = (els: readonly Transformable[]): Rect | null =>
  unionRects(els.map(getElementBounds));

export const rectsIntersect = (a: Rect, b: Rect): boolean =>
  a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;

export const rectContainsRect = (outer: Rect, inner: Rect): boolean =>
  inner.x >= outer.x && inner.y >= outer.y &&
  inner.x + inner.w <= outer.x + outer.w && inner.y + inner.h <= outer.y + outer.h;

export const rectContainsPoint = (r: Rect, p: Point): boolean =>
  p.x >= r.x && p.x <= r.x + r.w && p.y >= r.y && p.y <= r.y + r.h;

export function pointInRotatedRect(p: Point, rect: Rect, rotation = 0): boolean {
  const local = rotatePoint(p, rectCenter(rect), -rotation);
  return rectContainsPoint(rect, local);
}

/* ───────────── Hit testing & marquee ───────────── */

type Selectable = Transformable & { hidden: boolean; locked: boolean };

/** Top-most element under a point. Elements are in z-order (last = top). */
export function hitTest<T extends Selectable>(
  elements: readonly T[],
  point: Point,
  opts: { includeLocked?: boolean; tolerance?: number } = {},
): T | null {
  const { includeLocked = false, tolerance = 0 } = opts;
  for (let i = elements.length - 1; i >= 0; i--) {
    const el = elements[i];
    if (!el || el.hidden || (el.locked && !includeLocked)) continue;
    const box = tolerance ? expandRect(el, tolerance) : el;
    if (pointInRotatedRect(point, box, el.rotation)) return el;
  }
  return null;
}

export function elementsInRect<T extends Selectable>(
  elements: readonly T[],
  marquee: Rect,
  mode: 'intersect' | 'contain' = 'intersect',
): T[] {
  return elements.filter((el) => {
    if (el.hidden || el.locked) return false;
    const b = getElementBounds(el);
    return mode === 'contain' ? rectContainsRect(marquee, b) : rectsIntersect(marquee, b);
  });
}

/* ───────────── Grid & snapping ───────────── */

export const snapToGrid = (v: number, grid: number): number => (grid > 0 ? roundTo(v, grid) : v);
export const snapRectToGrid = (r: Rect, grid: number): Rect => ({
  ...r, x: snapToGrid(r.x, grid), y: snapToGrid(r.y, grid),
});

/** Zeroes the smaller axis of a drag delta (shift-drag behavior). */
export function lockAxis(delta: Point): Point {
  return Math.abs(delta.x) >= Math.abs(delta.y) ? { x: delta.x, y: 0 } : { x: 0, y: delta.y };
}

type Axis = 'x' | 'y';

/** A vertical (axis "x") or horizontal (axis "y") smart-guide line to draw. */
export interface Guide {
  axis: Axis;
  position: number;
  start: number;
  end: number;
}

export interface SnapOptions {
  /** Max distance in slide px at which snapping engages */
  threshold: number;
  /** Include the slide's edges and center lines as targets */
  canvas?: Size;
}

export interface SnapResult { dx: number; dy: number; guides: Guide[] }

const anchors = (r: Rect, axis: Axis): [number, number, number] =>
  axis === 'x' ? [r.x, r.x + r.w / 2, r.x + r.w] : [r.y, r.y + r.h / 2, r.y + r.h];
const crossSpan = (r: Rect, axis: Axis): [number, number] =>
  axis === 'x' ? [r.y, r.y + r.h] : [r.x, r.x + r.w];

function snapAxis(moving: Rect, targets: readonly Rect[], axis: Axis, threshold: number) {
  const mine = anchors(moving, axis);
  let best = Number.POSITIVE_INFINITY;
  for (const t of targets) {
    for (const ta of anchors(t, axis)) {
      for (const ma of mine) {
        const d = ta - ma;
        if (Math.abs(d) <= threshold && Math.abs(d) < Math.abs(best)) best = d;
      }
    }
  }
  if (!Number.isFinite(best)) return { delta: 0, guides: [] as Guide[] };

  const shifted: Rect = axis === 'x' ? { ...moving, x: moving.x + best } : { ...moving, y: moving.y + best };
  const shiftedAnchors = anchors(shifted, axis);
  const guides = new Map<string, Guide>();
  for (const t of targets) {
    for (const ta of anchors(t, axis)) {
      if (!shiftedAnchors.some((ma) => Math.abs(ma - ta) < 0.5)) continue;
      const [a0, a1] = crossSpan(shifted, axis);
      const [b0, b1] = crossSpan(t, axis);
      const key = ta.toFixed(2);
      const start = Math.min(a0, b0);
      const end = Math.max(a1, b1);
      const existing = guides.get(key);
      guides.set(
        key,
        existing
          ? { ...existing, start: Math.min(existing.start, start), end: Math.max(existing.end, end) }
          : { axis, position: ta, start, end },
      );
    }
  }
  return { delta: best, guides: [...guides.values()] };
}

/**
 * Smart snapping: aligns the moving rect's edges and center to other elements
 * (and optionally the slide). Apply dx/dy to the rect and draw `guides`.
 */
export function computeSnap(moving: Rect, targets: readonly Rect[], opts: SnapOptions): SnapResult {
  const all = opts.canvas ? [...targets, { x: 0, y: 0, w: opts.canvas.w, h: opts.canvas.h }] : targets;
  const sx = snapAxis(moving, all, 'x', opts.threshold);
  const sy = snapAxis({ ...moving, x: moving.x + sx.delta }, all, 'y', opts.threshold);
  return { dx: sx.delta, dy: sy.delta, guides: [...sx.guides, ...sy.guides] };
}

/* ───────────── Align & distribute ───────────── */

export type AlignMode = 'left' | 'center' | 'right' | 'top' | 'middle' | 'bottom';
export interface Box { id: Id; rect: Rect }
export interface Move { id: Id; dx: number; dy: number }

/** Aligns boxes (use rotated bounds) to each other, or to `reference` (e.g. the slide). */
export function alignBoxes(boxes: readonly Box[], mode: AlignMode, reference?: Rect): Move[] {
  if (boxes.length === 0) return [];
  const ref = reference ?? (unionRects(boxes.map((b) => b.rect)) as Rect);
  return boxes.map(({ id, rect }) => {
    let dx = 0;
    let dy = 0;
    switch (mode) {
      case 'left': dx = ref.x - rect.x; break;
      case 'center': dx = ref.x + ref.w / 2 - (rect.x + rect.w / 2); break;
      case 'right': dx = ref.x + ref.w - (rect.x + rect.w); break;
      case 'top': dy = ref.y - rect.y; break;
      case 'middle': dy = ref.y + ref.h / 2 - (rect.y + rect.h / 2); break;
      case 'bottom': dy = ref.y + ref.h - (rect.y + rect.h); break;
    }
    return { id, dx, dy };
  });
}

/** Equalizes gaps between boxes. Needs 3+; the outer two stay put. */
export function distributeBoxes(boxes: readonly Box[], axis: 'horizontal' | 'vertical'): Move[] {
  if (boxes.length < 3) return [];
  const horiz = axis === 'horizontal';
  const pos = (r: Rect) => (horiz ? r.x : r.y);
  const len = (r: Rect) => (horiz ? r.w : r.h);
  const sorted = [...boxes].sort((a, b) => pos(a.rect) - pos(b.rect));
  const first = sorted[0]!.rect;
  const last = sorted[sorted.length - 1]!.rect;
  const total = sorted.reduce((sum, b) => sum + len(b.rect), 0);
  const gap = (pos(last) + len(last) - pos(first) - total) / (sorted.length - 1);
  let cursor = pos(first);
  return sorted.map(({ id, rect }) => {
    const move = cursor - pos(rect);
    cursor += len(rect) + gap;
    return horiz ? { id, dx: move, dy: 0 } : { id, dx: 0, dy: move };
  });
}

/* ───────────── Resize ───────────── */

export type ResizeHandle = 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w' | 'nw';

const HANDLE_VECTORS: Record<ResizeHandle, readonly [number, number]> = {
  n: [0, -1], ne: [1, -1], e: [1, 0], se: [1, 1],
  s: [0, 1], sw: [-1, 1], w: [-1, 0], nw: [-1, -1],
};

export const ALL_HANDLES = Object.keys(HANDLE_VECTORS) as ResizeHandle[];

export interface ResizeOptions {
  rotation?: number;
  /** Preserve the starting aspect ratio (usually while holding shift) */
  keepAspect?: boolean;
  /** Resize around the center (usually while holding alt) */
  fromCenter?: boolean;
  minSize?: number;
}

/**
 * Rotation-aware resize. `delta` is the pointer movement since drag start,
 * in slide coordinates. The opposite edge/corner stays fixed in the world.
 */
export function resizeRect(
  start: Rect,
  handle: ResizeHandle,
  delta: Point,
  { rotation = 0, keepAspect = false, fromCenter = false, minSize = 1 }: ResizeOptions = {},
): Rect {
  const [sx, sy] = HANDLE_VECTORS[handle];
  const local = rotatePoint(delta, ORIGIN, -rotation);
  const factor = fromCenter ? 2 : 1;

  let w = start.w + sx * local.x * factor;
  let h = start.h + sy * local.y * factor;

  if (keepAspect && start.w > 0 && start.h > 0) {
    if (sx !== 0 && sy !== 0) {
      const kx = w / start.w;
      const ky = h / start.h;
      const k = Math.abs(kx - 1) >= Math.abs(ky - 1) ? kx : ky;
      w = start.w * k;
      h = start.h * k;
    } else if (sx !== 0) {
      h = (w * start.h) / start.w;
    } else {
      w = (h * start.w) / start.h;
    }
    const kMin = Math.max(minSize / start.w, minSize / start.h);
    if (w / start.w < kMin) {
      w = start.w * kMin;
      h = start.h * kMin;
    }
  } else {
    if (sx !== 0) w = Math.max(minSize, w);
    if (sy !== 0) h = Math.max(minSize, h);
  }

  const startCenter = rectCenter(start);
  let center = startCenter;
  if (!fromCenter) {
    const shift = rotatePoint({ x: (sx * (w - start.w)) / 2, y: (sy * (h - start.h)) / 2 }, ORIGIN, rotation);
    center = { x: startCenter.x + shift.x, y: startCenter.y + shift.y };
  }
  return rectFromCenter(center, w, h);
}

/* ───────────── Rotate ───────────── */

/** Angle of `p` around `center` in degrees: 0 = straight up, clockwise positive. */
export const angleFromCenter = (center: Point, p: Point): number =>
  radToDeg(Math.atan2(p.x - center.x, -(p.y - center.y)));

export interface RotateOptions {
  /** Hard snap step in degrees (e.g. 15 while holding shift) */
  snapStep?: number;
  /** Soft snap to every 45° when within this many degrees. Default 3, 0 disables. */
  magnetTolerance?: number;
}

export function rotateByPointer(
  center: Point,
  startPointer: Point,
  currentPointer: Point,
  startRotation: number,
  { snapStep, magnetTolerance = 3 }: RotateOptions = {},
): number {
  const delta = shortestAngleDelta(angleFromCenter(center, startPointer), angleFromCenter(center, currentPointer));
  let angle = normalizeAngle(startRotation + delta);
  if (snapStep) {
    angle = normalizeAngle(roundTo(angle, snapStep));
  } else if (magnetTolerance > 0) {
    const nearest = roundTo(angle, 45);
    if (Math.abs(shortestAngleDelta(angle, nearest)) <= magnetTolerance) angle = normalizeAngle(nearest);
  }
  return roundTo(angle, 0.01);
}

/* ───────────── Viewport helpers ───────────── */

/** Scale that fits `content` inside `container`, minus padding. */
export function scaleToFit(
  content: Size,
  container: Size,
  opts: { padding?: number; max?: number } = {},
): number {
  const { padding = 0, max = Infinity } = opts;
  const sx = (container.w - padding * 2) / content.w;
  const sy = (container.h - padding * 2) / content.h;
  return Math.max(0.01, Math.min(sx, sy, max));
}

/** Fits `inner` into `outer`, centered. 'contain' letterboxes; 'cover' fills and overflows. */
export function fitRect(inner: Size, outer: Rect, mode: 'contain' | 'cover' = 'contain'): Rect {
  const rx = outer.w / inner.w;
  const ry = outer.h / inner.h;
  const k = mode === 'contain' ? Math.min(rx, ry) : Math.max(rx, ry);
  const w = inner.w * k;
  const h = inner.h * k;
  return { x: outer.x + (outer.w - w) / 2, y: outer.y + (outer.h - h) / 2, w, h };
}

/** Pointer (client px) -> slide coordinates, given the canvas's on-screen rect and scale. */
export function screenToSlide(client: Point, canvasRect: Pick<Rect, 'x' | 'y'>, scale: number): Point {
  return { x: (client.x - canvasRect.x) / scale, y: (client.y - canvasRect.y) / scale };
}

export function slideToScreen(p: Point, canvasRect: Pick<Rect, 'x' | 'y'>, scale: number): Point {
  return { x: p.x * scale + canvasRect.x, y: p.y * scale + canvasRect.y };
}

/** Moves `rect` so it stays at least `margin` px visible inside `bounds`. */
export function keepRectVisible(rect: Rect, bounds: Size, margin = 40): Rect {
  return {
    ...rect,
    x: clamp(rect.x, margin - rect.w, bounds.w - margin),
    y: clamp(rect.y, margin - rect.h, bounds.h - margin),
  };
}
