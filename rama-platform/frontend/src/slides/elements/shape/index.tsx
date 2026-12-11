import { createShape } from '../../core/factories';
import { fillToCss, getBodyText, resolveColor } from '../../core/selectors';
import type { ShapeElement } from '../../core/types';
import { BodyLayer } from '../shared/richText';
import { boxStyle, dashArray, strokeCss } from '../shared/style';
import type { ElementDefinition, ElementViewProps } from '../types';
import { ShapeInspector } from './Inspector';
import { getShapePoints, POLYGON_KINDS } from './shapePaths';

function ShapeElementView({ el, theme, interactive, editing, resolveAsset, onCommitText, onEndEdit }: ElementViewProps<ShapeElement>) {
  const base = boxStyle(el, theme, interactive);
  const bg = fillToCss(el.fill, theme, resolveAsset);
  const bodyLayer = (
    <BodyLayer
      id={el.id}
      body={el.body}
      theme={theme}
      editing={editing}
      box={{ w: el.w, h: el.h }}
      onCommit={onCommitText}
      onEnd={onEndEdit}
    />
  );

  if (!POLYGON_KINDS.has(el.kind)) {
    return (
      <div
        data-el-id={el.id}
        style={{
          ...base,
          background: bg,
          border: el.stroke ? strokeCss(el.stroke, theme) : undefined,
          borderRadius: el.kind === 'ellipse' ? '50%' : el.kind === 'round-rect' && !el.cornerRadius ? Math.min(el.w, el.h) * 0.12 : el.cornerRadius,
        }}
      >
        {bodyLayer}
      </div>
    );
  }

  // clip-path cannot draw a border, so the fill is clipped and the outline is an SVG overlay.
  const pts = getShapePoints(el.kind, el.w, el.h, el.sides, el.innerRatio);
  const clip = `polygon(${pts.map((p) => `${p.x}px ${p.y}px`).join(', ')})`;
  return (
    <div data-el-id={el.id} style={{ ...base, boxShadow: undefined }}>
      <div style={{ position: 'absolute', inset: 0, background: bg, clipPath: clip }} />
      {el.stroke && (
        <svg width={el.w} height={el.h} style={{ position: 'absolute', inset: 0, overflow: 'visible' }} aria-hidden>
          <polygon
            points={pts.map((p) => `${p.x},${p.y}`).join(' ')}
            fill="none"
            stroke={resolveColor(el.stroke.color, theme)}
            strokeWidth={el.stroke.width}
            strokeDasharray={dashArray(el.stroke.style, el.stroke.width)}
            strokeLinejoin={el.stroke.join ?? 'round'}
            strokeLinecap={el.stroke.cap ?? 'round'}
          />
        </svg>
      )}
      {bodyLayer}
    </div>
  );
}

export const shapeElement: ElementDefinition<ShapeElement> = {
  type: 'shape',
  label: 'Shape',
  icon: '◻',
  View: ShapeElementView,
  Inspector: ShapeInspector,
  create: (overrides) => createShape(overrides),
  defaultSize: () => ({ w: 360, h: 220 }),
  getText: (el) => (el.body ? getBodyText(el.body) : ''),
  isTextEditable: (el) => !!el.body,
};
