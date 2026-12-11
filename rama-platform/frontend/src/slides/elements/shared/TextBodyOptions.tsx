import type { ListType, Paragraph, ShapeElement, TextBody, TextElement } from '../../core/types';
import { actions } from '../../store';
import { NumberField, SelectField, Section } from './fields';

/** Body-level options shared by text boxes and shapes that contain text. */
export function TextBodyOptions({ elements }: { elements: readonly (TextElement | ShapeElement)[] }) {
  const targets = elements.filter((e) => e.body);
  const first = targets[0]?.body;
  if (!first) return null;
  const ids = targets.map((e) => e.id);

  const edit = (fn: (b: TextBody) => TextBody) => {
    for (const el of targets) if (el.body) actions.elements.setTextBody(el.id, fn(el.body));
  };
  const setList = (list: ListType) =>
    edit((b) => ({
      ...b,
      paragraphs: b.paragraphs.map((p): Paragraph => ({ ...p, list: list === 'none' ? undefined : list })),
    }));

  return (
    <Section title="Text box">
      <SelectField
        label="Auto-fit"
        value={first.autoFit}
        options={[
          { value: 'none', label: 'None' },
          { value: 'shrink', label: 'Shrink text on overflow' },
          { value: 'grow', label: 'Let text overflow' },
        ]}
        onChange={(autoFit) => edit((b) => ({ ...b, autoFit }))}
      />
      <NumberField label="Padding" value={first.padding} min={0} onCommit={(padding) => edit((b) => ({ ...b, padding }))} />
      <NumberField
        label="Line height"
        value={first.style.lineHeight}
        min={0.5}
        max={5}
        step={0.05}
        onCommit={(lineHeight) => actions.elements.updateTextStyle({ lineHeight }, ids)}
      />
      <NumberField
        label="Letter spacing"
        value={first.style.letterSpacing}
        step={0.5}
        onCommit={(letterSpacing) => actions.elements.updateTextStyle({ letterSpacing }, ids)}
      />
      <SelectField<ListType>
        label="List"
        value={first.paragraphs[0]?.list ?? 'none'}
        options={[
          { value: 'none', label: 'None' },
          { value: 'bullet', label: 'Bullets' },
          { value: 'number', label: 'Numbered' },
        ]}
        onChange={setList}
      />
    </Section>
  );
}
