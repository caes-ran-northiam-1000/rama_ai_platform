import type { ArrowHead, LineElement } from '../../core/types';
import { actions } from '../../store';
import { SelectField, Section } from '../shared/fields';
import type { ElementInspectorProps } from '../types';

const HEADS: { value: ArrowHead; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'arrow', label: 'Arrow' },
  { value: 'triangle', label: 'Triangle' },
  { value: 'circle', label: 'Circle' },
  { value: 'diamond', label: 'Diamond' },
];

export function LineInspector({ elements }: ElementInspectorProps<LineElement>) {
  const first = elements[0];
  if (!first) return null;
  const ids = elements.map((e) => e.id);
  return (
    <Section title="Line ends">
      <SelectField
        label="Start"
        value={first.startArrow}
        options={HEADS}
        onChange={(startArrow) => actions.elements.updateElements({ startArrow }, { ids, types: ['line'] })}
      />
      <SelectField
        label="End"
        value={first.endArrow}
        options={HEADS}
        onChange={(endArrow) => actions.elements.updateElements({ endArrow }, { ids, types: ['line'] })}
      />
    </Section>
  );
}
