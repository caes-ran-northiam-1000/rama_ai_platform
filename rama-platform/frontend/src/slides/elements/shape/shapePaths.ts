import type { Point, ShapeKind } from '../../core/types';

/** Shapes drawn as clip-path polygons. The rest use CSS borders and radii. */
export const POLYGON_KINDS: ReadonlySet<ShapeKind> = new Set<ShapeKind>([
  'triangle', 'right-triangle', 'diamond', 'pentagon', 'hexagon', 'star',
  'arrow-right', 'chevron', 'callout', 'heart', 'cross',
]);

type Norm = [number, number][];

const regular = (n: number, rot = -Math.PI / 2): Norm =>
  Array.from({ length: n }, (_, i): [number, number] => {
    const a = rot + (i * 2 * Math.PI) / n;
    return [0.5 + 0.5 * Math.cos(a), 0.5 + 0.5 * Math.sin(a)];
  });

const star = (points: number, inner: number, rot = -Math.PI / 2): Norm => {
  const out: Norm = [];
  for (let i = 0; i < points * 2; i++) {
    const r = i % 2 === 0 ? 0.5 : 0.5 * inner;
    const a = rot + (i * Math.PI) / points;
    out.push([0.5 + r * Math.cos(a), 0.5 + r * Math.sin(a)]);
  }
  return out;
};

const heart = (): Norm =>
  Array.from({ length: 72 }, (_, i): [number, number] => {
    const t = (i / 72) * 2 * Math.PI;
    const x = 16 * Math.sin(t) ** 3;
    const y = 13 * Math.cos(t) - 5 * Math.cos(2 * t) - 2 * Math.cos(3 * t) - Math.cos(4 * t);
    return [(x + 16) / 32, (12 - y) / 29];
  });

const TABLE: Partial<Record<ShapeKind, (sides: number, inner: number) => Norm>> = {
  triangle: () => [[0.5, 0], [1, 1], [0, 1]],
  'right-triangle': () => [[0, 0], [0, 1], [1, 1]],
  diamond: () => [[0.5, 0], [1, 0.5], [0.5, 1], [0, 0.5]],
  pentagon: () => regular(5),
  hexagon: () => regular(6, 0),
  star: (sides, inner) => star(sides || 5, inner || 0.5),
  'arrow-right': () => [[0, 0.25], [0.6, 0.25], [0.6, 0], [1, 0.5], [0.6, 1], [0.6, 0.75], [0, 0.75]],
  chevron: () => [[0, 0], [0.7, 0], [1, 0.5], [0.7, 1], [0, 1], [0.3, 0.5]],
  callout: () => [[0, 0], [1, 0], [1, 0.75], [0.4, 0.75], [0.2, 1], [0.2, 0.75], [0, 0.75]],
  cross: () => [
    [0.33, 0], [0.67, 0], [0.67, 0.33], [1, 0.33], [1, 0.67], [0.67, 0.67],
    [0.67, 1], [0.33, 1], [0.33, 0.67], [0, 0.67], [0, 0.33], [0.33, 0.33],
  ],
  heart: () => heart(),
};

/** Polygon vertices in element-local px for a w x h box. */
export function getShapePoints(kind: ShapeKind, w: number, h: number, sides?: number, inner?: number): Point[] {
  const norm = TABLE[kind]?.(sides ?? 5, inner ?? 0.5) ?? [[0, 0], [1, 0], [1, 1], [0, 1]];
  return norm.map(([u, v]) => ({ x: u * w, y: v * h }));
}
