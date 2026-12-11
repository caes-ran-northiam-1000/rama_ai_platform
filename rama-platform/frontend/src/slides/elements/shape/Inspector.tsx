import type { ShapeElement, ShapeKind } from '../../core/types';
import { actions } from '../../store';
import { NumberField, RangeField, SelectField, Section } from '../shared/fields';
import { TextBodyOptions } from '../shared/TextBodyOptions';
import type { ElementInspectorProps } from '../types';

export const SHAPE_KINDS: { value: ShapeKind; label: string }[] = [
  { value: 'rect', label: 'Rectangle' },
  { value: 'round-rect', label: 'Rounded rectangle' },
  { value: 'ellipse', label: 'Ellipse' },
  { value: 'triangle', label: 'Triangle' },
  { value: 'right-triangle', label: 'Right triangle' },
  { value: 'diamond', label: 'Diamond' },
  { value: 'pentagon', label: 'Pentagon' },
  { value: 'hexagon', label: 'Hexagon' },
  { value: 'star', label: 'Star' },
  { value: 'arrow-right', label: 'Arrow' },
  { value: 'chevron', label: 'Chevron' },
  { value: 'callout', label: 'Callout' },
  { value: 'heart', label: 'Heart' },
  { value: 'cross', label: 'Cross' },
];

export function ShapeInspector({ elements }: ElementInspectorProps<ShapeElement>) {
  const first = elements[0];
  if (!first) return null;
  const ids = elements.map((e) => e.id);
  const allStars = elements.every((e) => e.kind === 'star');
  const anyWithoutText = elements.some((e) => !e.body);

  return (
    <>
      <Section title="Shape">
        <SelectField
          label="Kind"
          value={first.kind}
          options={SHAPE_KINDS}
          onChange={(kind) => actions.elements.updateElements({ kind }, { ids, types: ['shape'], label: 'Change shape' })}
        />
        {allStars && (
          <>
            <NumberField
              label="Points"
              value={first.sides ?? 5}
              min={3}
              max={32}
              onCommit={(sides) => actions.elements.updateElements({ sides: Math.round(sides) }, { ids, types: ['shape'] })}
            />
            <RangeField
              label="Inner radius"
              value={first.innerRatio ?? 0.5}
              min={0.1}
              max={0.95}
              onChange={(innerRatio) => actions.elements.updateElements({ innerRatio }, { ids, types: ['shape'] })}
            />
          </>
        )}
        {anyWithoutText && (
          <button type="button" className="sl-btn sl-btn--small" onClick={() => actions.elements.updateTextStyle({}, ids)}>
            Add text to shape
          </button>
        )}
      </Section>
      <TextBodyOptions elements={elements} />
    </>
  );
}
