import type { ImageElement, ImageFilters } from '../../core/types';
import { actions } from '../../store';
import { RangeField, SelectField, Section } from '../shared/fields';
import type { ElementInspectorProps } from '../types';

export function ImageInspector({ elements }: ElementInspectorProps<ImageElement>) {
  const first = elements[0];
  if (!first) return null;
  const ids = elements.map((e) => e.id);
  const f = first.filters ?? {};

  const setFilter = (key: keyof ImageFilters, value: number) =>
    actions.elements.updateElements(
      { filters: { ...(first.filters ?? {}), [key]: value } },
      { ids, types: ['image'], label: 'Image filter', mergeKey: `img-${key}` },
    );

  /** Zoom crops around the center of the source image. 1 = no crop. */
  const zoom = first.crop ? 1 / Math.max(first.crop.w, 0.01) : 1;
  const setZoom = (z: number) => {
    const s = 1 / z;
    actions.elements.updateElements(
      { crop: z <= 1.001 ? undefined : { x: (1 - s) / 2, y: (1 - s) / 2, w: s, h: s } },
      { ids, types: ['image'], label: 'Crop', mergeKey: 'img-crop' },
    );
  };

  return (
    <Section title="Picture">
      <SelectField
        label="Fit"
        value={first.fit}
        options={[
          { value: 'cover', label: 'Cover' },
          { value: 'contain', label: 'Contain' },
          { value: 'stretch', label: 'Stretch' },
        ]}
        onChange={(fit) => actions.elements.updateElements({ fit }, { ids, types: ['image'] })}
      />
      <RangeField label="Zoom crop" value={zoom} min={1} max={4} step={0.05} onChange={setZoom} />
      <RangeField label="Brightness" value={f.brightness ?? 1} min={0} max={2} step={0.05} onChange={(v) => setFilter('brightness', v)} />
      <RangeField label="Contrast" value={f.contrast ?? 1} min={0} max={2} step={0.05} onChange={(v) => setFilter('contrast', v)} />
      <RangeField label="Saturation" value={f.saturate ?? 1} min={0} max={2} step={0.05} onChange={(v) => setFilter('saturate', v)} />
      <RangeField label="Grayscale" value={f.grayscale ?? 0} min={0} max={1} step={0.05} onChange={(v) => setFilter('grayscale', v)} />
      <RangeField label="Blur" value={f.blur ?? 0} min={0} max={40} step={0.5} onChange={(v) => setFilter('blur', v)} />
      <button
        type="button"
        className="sl-btn sl-btn--small"
        onClick={() => actions.elements.updateElements({ filters: undefined, crop: undefined }, { ids, types: ['image'], label: 'Reset picture' })}
      >
        Reset picture
      </button>
    </Section>
  );
}
