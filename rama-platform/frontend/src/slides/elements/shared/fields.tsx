import { useState, type ReactNode } from 'react';

/* Minimal inspector form kit. Uses the same .sl-* classes as the main Inspector. */

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="sl-section">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

export function SelectField<T extends string>({
  label, value, options, onChange,
}: {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <label className="sl-field">
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value as T)}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>{o.label}</option>
        ))}
      </select>
    </label>
  );
}

export function RangeField({
  label, value, min, max, step = 0.01, onChange,
}: {
  label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void;
}) {
  return (
    <label className="sl-field">
      <span>{label}</span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  );
}

export function NumberField({
  label, value, min, max, step = 1, onCommit,
}: {
  label: string; value: number; min?: number; max?: number; step?: number; onCommit: (v: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft !== null) {
      const n = Number(draft);
      if (draft.trim() !== '' && Number.isFinite(n)) onCommit(Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n)));
    }
    setDraft(null);
  };
  return (
    <label className="sl-field">
      <span>{label}</span>
      <input
        type="number"
        value={draft ?? String(Math.round(value * 100) / 100)}
        step={step}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
        }}
      />
    </label>
  );
}
