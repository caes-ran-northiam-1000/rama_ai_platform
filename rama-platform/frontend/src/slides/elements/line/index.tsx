import type { ReactNode } from 'react';
import { createLine } from '../../core/factories';
import { resolveColor } from '../../core/selectors';
import type { ArrowHead, LineElement, Point } from '../../core/types';
import { boxStyle, dashArray } from '../shared/style';
import type { ElementDefinition, ElementViewProps } from '../types';
import { LineInspector } from './Inspector';

function arrowHead(at: Point, angle: number, kind: ArrowHead, color: string, width: number): ReactNode {
  if (kind === 'none') return null;
  const s = Math.max(10, width * 3.5);
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const rot = (dx: number, dy: number): Point => ({ x: at.x + dx * cos - dy * sin, y: at.y + dx * sin + dy * cos });
  const fmt = (p: Point) => `${p.x},${p.y}`;

  switch (kind) {
    case 'arrow':
      return (
        <polyline
          points={[rot(-s, -s / 2), at, rot(-s, s / 2)].map(fmt).join(' ')}
          fill="none"
          stroke={color}
          strokeWidth={width}
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      );
    case 'triangle':
      return <polygon points={[at, rot(-s, -s / 2), rot(-s, s / 2)].map(fmt).join(' ')} fill={color} />;
    case 'diamond':
      return <polygon points={[at, rot(-s / 2, -s / 2), rot(-s, 0), rot(-s / 2, s / 2)].map(fmt).join(' ')} fill={color} />;
    case 'circle':
      return <circle cx={at.x} cy={at.y} r={s / 2} fill={color} />;
    default:
      return null;
  }
}

function LineElementView({ el, theme, interactive }: ElementViewProps<LineElement>) {
  const color = resolveColor(el.stroke.color, theme);
  const angle = Math.atan2(el.h, el.w);
  const start = { x: 0, y: 0 };
  const end = { x: el.w, y: el.h };
  return (
    <svg
      data-el-id={el.id}
      width={el.w}
      height={el.h}
      style={{ ...boxStyle(el, theme, interactive), overflow: 'visible' }}
      aria-hidden
    >
      <line
        x1={start.x}
        y1={start.y}
        x2={end.x}
        y2={end.y}
        stroke={color}
        strokeWidth={el.stroke.width}
        strokeDasharray={dashArray(el.stroke.style, el.stroke.width)}
        strokeLinecap={el.stroke.cap ?? 'round'}
      />
      {arrowHead(start, angle + Math.PI, el.startArrow, color, el.stroke.width)}
      {arrowHead(end, angle, el.endArrow, color, el.stroke.width)}
    </svg>
  );
}

export const lineElement: ElementDefinition<LineElement> = {
  type: 'line',
  label: 'Line',
  icon: '╱',
  View: LineElementView,
  Inspector: LineInspector,
  create: (overrides) => createLine(overrides),
  defaultSize: () => ({ w: 400, h: 0 }),
};
