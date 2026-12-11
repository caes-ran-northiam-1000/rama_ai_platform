import { useEffect, useState, type ReactNode } from 'react';
import { DEFAULT_THEME, NO_FILL, solid } from '../../core/factories';
import { THEME_PRESETS } from '../../themes/defaultThemes';
import { ElementTypeInspectors } from '../../elements/ElementInspectors';
import { getTimeline, type History } from '../../core/history';
import { resolveColor } from '../../core/selectors';
import type {
  Deck,
  ElementPatch,
  ElementType,
  Fill,
  Slide,
  SlideElement,
  SlideTransition,
  Stroke,
  TextBody,
  TextRun,
  TextStyle,
  Theme,
  ThemeColors,
  ThemeFonts,
} from '../../core/types';
import { hasTextBody } from '../../core/types';
import {
  actions,
  useActiveSlide,
  useDeckStore,
  useSelectedElements,
  useUiStore,
  type SidePanelTab,
} from '../../store';
import { getAnimationSteps } from '../../core/selectors';

/* ───────────── presets ───────────── */

const TABS: { id: SidePanelTab; label: string }[] = [
  { id: 'format', label: 'Format' },
  { id: 'animate', label: 'Animate' },
  { id: 'theme', label: 'Theme' },
  { id: 'history', label: 'History' },
];

/* ───────────── shared field primitives ───────────── */

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="sl-section">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

function NumberField({
  label,
  value,
  onCommit,
  step = 1,
  min,
  max,
}: {
  label: string;
  value: number;
  onCommit: (v: number) => void;
  step?: number;
  min?: number;
  max?: number;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft !== null) {
      const n = Number(draft);
      if (Number.isFinite(n)) {
        const clamped = Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n));
        onCommit(clamped);
      }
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

function TextField({
  label,
  value,
  onCommit,
  placeholder,
}: {
  label: string;
  value: string;
  onCommit: (v: string) => void;
  placeholder?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <label className="sl-field">
      <span>{label}</span>
      <input
        type="text"
        value={draft ?? value}
        placeholder={placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (draft !== null && draft !== value) onCommit(draft);
          setDraft(null);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
        }}
      />
    </label>
  );
}

function SelectField<T extends string>({
  label,
  value,
  options,
  onChange,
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

function CheckField({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="sl-check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

function ColorField({ label, value, theme, onChange }: { label: string; value: string; theme: Theme; onChange: (hex: string) => void }) {
  const resolved = resolveColor(value, theme);
  const hex = /^#[0-9a-f]{6}$/i.test(resolved) ? resolved : '#000000';
  return (
    <label className="sl-field">
      <span>{label}</span>
      <input type="color" value={hex} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

/* ───────────── tabs ───────────── */

export function Inspector() {
  const tab = useUiStore((s) => s.rightTab);
  const setTab = useUiStore((s) => s.setRightTab);
  return (
    <div className="sl-inspector">
      <div role="tablist" className="sl-tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={tab === t.id}
            className={`sl-tab${tab === t.id ? ' is-active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div className="sl-inspector__body" role="tabpanel">
        {tab === 'format' && <FormatPanel />}
        {tab === 'animate' && <AnimatePanel />}
        {tab === 'theme' && <ThemePanel />}
        {tab === 'history' && <HistoryPanel />}
      </div>
    </div>
  );
}

/* ───────────── format ───────────── */

function FormatPanel() {
  const slide = useActiveSlide();
  const els = useSelectedElements();
  if (!slide) return null;
  if (els.length === 0) return <SlideProps slide={slide} />;
  return <ElementProps elements={els} />;
}

function SlideProps({ slide }: { slide: Slide }) {
  const theme = useDeckStore((s) => s.deck?.theme) ?? DEFAULT_THEME;
  const bg = slide.background.type === 'solid' ? slide.background.color : '@background';
  const transitionTypes = ['none', 'fade', 'slide', 'push', 'zoom', 'flip'] as const;
  const t = slide.transition;
  const setT = (patch: Partial<SlideTransition>) =>
    actions.slides.setSlideTransition({ ...t, ...patch }, [slide.id]);

  return (
    <>
      <Section title="Slide">
        <TextField
          label="Name"
          value={slide.name ?? ''}
          placeholder="Automatic"
          onCommit={(v) => actions.slides.renameSlide(v, slide.id)}
        />
        <ColorField label="Background" value={bg} theme={theme} onChange={(c) => actions.slides.setSlideBackground(solid(c), [slide.id])} />
        <CheckField label="Hidden in slideshow" checked={slide.hidden} onChange={() => actions.slides.toggleSlidesHidden([slide.id])} />
      </Section>
      <Section title="Transition">
        <SelectField
          label="Effect"
          value={t.type}
          options={transitionTypes.map((v) => ({ value: v, label: v }))}
          onChange={(type) => setT({ type })}
        />
        <NumberField label="Duration (ms)" value={t.durationMs} min={0} max={10_000} step={50} onCommit={(durationMs) => setT({ durationMs })} />
        <NumberField
          label="Auto-advance (s, 0 = off)"
          value={(slide.autoAdvanceMs ?? 0) / 1000}
          min={0}
          step={0.5}
          onCommit={(s) => actions.slides.setAutoAdvance(s > 0 ? s * 1000 : null, [slide.id])}
        />
      </Section>
    </>
  );
}

/** Marks shared by every run of the given bodies, read from the first run. */
function firstRun(bodies: readonly TextBody[]): Partial<TextRun> {
  return bodies[0]?.paragraphs[0]?.runs[0] ?? {};
}

function ElementProps({ elements }: { elements: readonly SlideElement[] }) {
  const theme = useDeckStore((s) => s.deck?.theme) ?? DEFAULT_THEME;
  const ids = elements.map((e) => e.id);
  const single = elements.length === 1 ? elements[0]! : null;

  const patch = (p: Partial<Record<string, unknown>>, types?: readonly ElementType[]) =>
    actions.elements.updateElements(p as ElementPatch, { ids, types: types ? [...types] : undefined });

  const fillEl = elements.find((e) => e.type === 'text' || e.type === 'shape');
  const fillValue = fillEl && fillEl.fill.type === 'solid' ? fillEl.fill.color : '@background';
  const strokeEl = elements.find((e) => e.type === 'text' || e.type === 'shape' || e.type === 'line');
  const stroke: Stroke | null =
    strokeEl ? (strokeEl as { stroke: Stroke }).stroke : null;

  const bodies: TextBody[] = elements.flatMap((e) => (hasTextBody(e) && e.body ? [e.body] : []));
  const style: TextStyle | undefined = bodies[0]?.style;
  const marks = firstRun(bodies);
  const hasText = bodies.length > 0;
  const hasLine = elements.some((e) => e.type === 'line');

  const setStroke = (next: Stroke | null) =>
    actions.elements.updateElements({ stroke: next } as ElementPatch, {
      ids,
      types: elements.some((e) => e.type === 'line') ? ['line'] : ['text', 'shape', 'image'],
    });

  const setFill = (fill: Fill) => patch({ fill }, ['text', 'shape']);

  return (
    <>
      {single && (
        <Section title="Arrange">
          <div className="sl-grid2">
            <NumberField label="X" value={single.x} onCommit={(x) => actions.elements.updateElements({ x }, { ids })} />
            <NumberField label="Y" value={single.y} onCommit={(y) => actions.elements.updateElements({ y }, { ids })} />
            <NumberField label="W" value={single.w} min={1} onCommit={(w) => actions.elements.updateElements({ w }, { ids })} />
            <NumberField label="H" value={single.h} min={1} onCommit={(h) => actions.elements.updateElements({ h }, { ids })} />
            <NumberField label="Rotation°" value={single.rotation} step={1} onCommit={(rotation) => actions.elements.transform({ [single.id]: { rotation } })} />
          </div>
        </Section>
      )}

      <Section title="Appearance">
        <label className="sl-field">
          <span>Opacity</span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.01}
            value={elements[0]!.opacity}
            onChange={(e) => actions.elements.updateElements({ opacity: Number(e.target.value) }, { ids, mergeKey: 'opacity' })}
          />
        </label>
        <CheckField label="Locked" checked={elements.every((e) => e.locked)} onChange={(v) => actions.elements.setLocked(v, ids)} />
        <CheckField label="Hidden" checked={elements.every((e) => e.hidden)} onChange={(v) => actions.elements.setHidden(v, ids)} />
        {single && (
          <TextField label="Alt text" value={single.altText ?? ''} onCommit={(altText) => actions.elements.updateElements({ altText }, { ids })} />
        )}
        {single && (
          <TextField label="Link" value={single.link ?? ''} placeholder="https://…" onCommit={(link) => actions.elements.updateElements({ link: link || undefined }, { ids })} />
        )}
      </Section>

      {(fillEl || hasLine) && (
        <Section title="Fill & outline">
          {fillEl && (
            <>
              <ColorField label="Fill" value={fillValue} theme={theme} onChange={(c) => setFill(solid(c))} />
              <button type="button" className="sl-btn sl-btn--small" onClick={() => setFill(NO_FILL)}>No fill</button>
            </>
          )}
          {(strokeEl || hasLine) && (
            <>
              {!hasLine && (
                <CheckField
                  label="Outline"
                  checked={!!stroke}
                  onChange={(on) => setStroke(on ? { color: '@text', width: 2, style: 'solid' } : null)}
                />
              )}
              {stroke && (
                <>
                  <ColorField label="Outline color" value={stroke.color} theme={theme} onChange={(c) => setStroke({ ...stroke, color: c })} />
                  <NumberField label="Outline width" value={stroke.width} min={0} max={500} onCommit={(width) => setStroke({ ...stroke, width })} />
                  <SelectField
                    label="Dash"
                    value={stroke.style}
                    options={[
                      { value: 'solid', label: 'Solid' },
                      { value: 'dashed', label: 'Dashed' },
                      { value: 'dotted', label: 'Dotted' },
                    ]}
                    onChange={(s) => setStroke({ ...stroke, style: s })}
                  />
                </>
              )}
            </>
          )}
          {elements.some((e) => e.type !== 'line') && (
            <NumberField
              label="Corner radius"
              value={single && 'cornerRadius' in single ? single.cornerRadius : 0}
              min={0}
              onCommit={(cornerRadius) => patch({ cornerRadius }, ['text', 'shape', 'image'])}
            />
          )}
        </Section>
      )}

      <ElementTypeInspectors elements={elements} />

      {hasText && style && (
        <Section title="Text">
          <SelectField
            label="Font"
            value={style.fontFamily}
            options={[
              { value: '@heading', label: 'Heading (theme)' },
              { value: '@body', label: 'Body (theme)' },
              { value: '@mono', label: 'Mono (theme)' },
            ]}
            onChange={(fontFamily) => actions.elements.updateTextStyle({ fontFamily }, ids)}
          />
          <div className="sl-grid2">
            <NumberField label="Size" value={style.fontSize} min={1} max={2000} onCommit={(fontSize) => actions.elements.updateTextStyle({ fontSize }, ids)} />
            <SelectField
              label="Weight"
              value={String(style.fontWeight)}
              options={[300, 400, 500, 600, 700, 800].map((w) => ({ value: String(w), label: String(w) }))}
              onChange={(w) => actions.elements.updateTextStyle({ fontWeight: Number(w) }, ids)}
            />
          </div>
          <ColorField label="Text color" value={style.color} theme={theme} onChange={(color) => actions.elements.updateTextStyle({ color }, ids)} />
          <div className="sl-seg" role="group" aria-label="Alignment">
            {(['left', 'center', 'right', 'justify'] as const).map((a) => (
              <button
                key={a}
                type="button"
                className={style.align === a ? 'is-active' : ''}
                onClick={() => actions.elements.updateTextStyle({ align: a }, ids)}
              >
                {a[0]!.toUpperCase()}
              </button>
            ))}
          </div>
          <SelectField
            label="Vertical"
            value={style.verticalAlign}
            options={[
              { value: 'top', label: 'Top' },
              { value: 'middle', label: 'Middle' },
              { value: 'bottom', label: 'Bottom' },
            ]}
            onChange={(verticalAlign) => actions.elements.updateTextStyle({ verticalAlign }, ids)}
          />
          <div className="sl-seg" role="group" aria-label="Text marks">
            <button type="button" className={marks.bold ? 'is-active' : ''} onClick={() => actions.elements.applyTextMarks({ bold: !marks.bold }, ids)}>B</button>
            <button type="button" className={marks.italic ? 'is-active' : ''} onClick={() => actions.elements.applyTextMarks({ italic: !marks.italic }, ids)}><em>I</em></button>
            <button type="button" className={marks.underline ? 'is-active' : ''} onClick={() => actions.elements.applyTextMarks({ underline: !marks.underline }, ids)}><u>U</u></button>
            <button type="button" className={marks.strike ? 'is-active' : ''} onClick={() => actions.elements.applyTextMarks({ strike: !marks.strike }, ids)}><s>S</s></button>
            <button type="button" onClick={() => actions.elements.applyTextMarks({ bold: undefined, italic: undefined, underline: undefined, strike: undefined, color: undefined, highlight: undefined, fontFamily: undefined, fontSize: undefined, fontWeight: undefined, link: undefined }, ids)}>Clear</button>
          </div>
        </Section>
      )}
    </>
  );
}

/* ───────────── animate ───────────── */

function AnimatePanel() {
  const slide = useActiveSlide();
  const single = useSelectedElements()[0];
  const selCount = useSelectedElements().length;
  const [effect, setEffect] = useState<'fade' | 'fly' | 'zoom' | 'wipe' | 'spin' | 'pop'>('fade');
  const [trigger, setTrigger] = useState<'on-click' | 'with-previous' | 'after-previous'>('on-click');
  const [durationMs, setDurationMs] = useState(500);
  const [delayMs, setDelayMs] = useState(0);
  const [direction, setDirection] = useState<'left' | 'right' | 'up' | 'down'>('up');
  const [exit, setExit] = useState(false);

  useEffect(() => {
    const a = single?.animation;
    if (!a) return;
    setEffect(a.effect);
    setTrigger(a.trigger);
    setDurationMs(a.durationMs);
    setDelayMs(a.delayMs);
    setDirection(a.direction ?? 'up');
    setExit(!!a.exit);
  }, [single?.id, single?.animation]);

  if (!slide) return null;
  const steps = getAnimationSteps(slide);
  const ordered = steps.flatMap((s) => s.items.map((i) => i.elementId));

  const move = (id: string, dir: -1 | 1) => {
    const i = ordered.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= ordered.length) return;
    const next = [...ordered];
    [next[i], next[j]] = [next[j]!, next[i]!];
    actions.elements.reorderAnimations(next);
  };

  return (
    <>
      <Section title="Selected element">
        {selCount !== 1 || !single ? (
          <p className="sl-muted">Select one element to add an animation.</p>
        ) : (
          <>
            <SelectField
              label="Effect"
              value={effect}
              options={['fade', 'fly', 'zoom', 'wipe', 'spin', 'pop'].map((v) => ({ value: v as typeof effect, label: v }))}
              onChange={setEffect}
            />
            <SelectField
              label="Start"
              value={trigger}
              options={[
                { value: 'on-click', label: 'On click' },
                { value: 'with-previous', label: 'With previous' },
                { value: 'after-previous', label: 'After previous' },
              ]}
              onChange={setTrigger}
            />
            <div className="sl-grid2">
              <NumberField label="Duration ms" value={durationMs} min={0} step={50} onCommit={setDurationMs} />
              <NumberField label="Delay ms" value={delayMs} min={0} step={50} onCommit={setDelayMs} />
            </div>
            <SelectField
              label="Direction"
              value={direction}
              options={[
                { value: 'up', label: 'Up' },
                { value: 'down', label: 'Down' },
                { value: 'left', label: 'Left' },
                { value: 'right', label: 'Right' },
              ]}
              onChange={setDirection}
            />
            <CheckField label="Exit animation" checked={exit} onChange={setExit} />
            <div className="sl-row">
              <button
                type="button"
                className="sl-btn"
                onClick={() => actions.elements.setAnimation({ effect, trigger, durationMs, delayMs, direction, exit }, [single.id])}
              >
                Apply
              </button>
              {single.animation && (
                <button type="button" className="sl-btn" onClick={() => actions.elements.setAnimation(null, [single.id])}>
                  Remove
                </button>
              )}
            </div>
          </>
        )}
      </Section>

      <Section title="Sequence">
        {ordered.length === 0 && <p className="sl-muted">No animations on this slide.</p>}
        <ol className="sl-anim-list">
          {ordered.map((id, i) => {
            const el = slide.elements.find((e) => e.id === id);
            const a = el?.animation;
            return (
              <li key={id}>
                <span>{i + 1}. {el?.name ?? el?.type}</span>
                <span className="sl-muted">{a?.effect} · {a?.trigger}</span>
                <button type="button" aria-label="Move up" onClick={() => move(id, -1)}>↑</button>
                <button type="button" aria-label="Move down" onClick={() => move(id, 1)}>↓</button>
              </li>
            );
          })}
        </ol>
      </Section>
    </>
  );
}

/* ───────────── theme ───────────── */

function ThemePanel() {
  const theme = useDeckStore((s) => s.deck?.theme);
  if (!theme) return null;
  return (
    <>
      <Section title="Presets">
        <div className="sl-presets">
          {THEME_PRESETS.map((p) => (
            <button key={p.id} type="button" className="sl-preset" onClick={() => actions.theme.setTheme(p)}>
              <span className="sl-swatches">
                {[p.colors.background, p.colors.accent1, p.colors.accent2, p.colors.text].map((c, i) => (
                  <i key={i} style={{ background: c }} />
                ))}
              </span>
              {p.name}
            </button>
          ))}
        </div>
      </Section>
      <Section title="Colors">
        {(Object.keys(theme.colors) as (keyof ThemeColors)[]).map((token) => (
          <ColorField
            key={token}
            label={token}
            value={theme.colors[token]}
            theme={theme}
            onChange={(c) => actions.theme.updateThemeColors({ [token]: c } as Partial<ThemeColors>)}
          />
        ))}
      </Section>
      <Section title="Fonts">
        {(Object.keys(theme.fonts) as (keyof ThemeFonts)[]).map((token) => (
          <TextField
            key={token}
            label={token}
            value={theme.fonts[token]}
            onCommit={(v) => actions.theme.updateThemeFonts({ [token]: v } as Partial<ThemeFonts>)}
          />
        ))}
      </Section>
    </>
  );
}

/* ───────────── history ───────────── */

function HistoryPanel() {
  const history = useDeckStore((s) => s.history) as History<Deck> | null;
  if (!history) return null;
  const items = getTimeline(history);
  return (
    <ol className="sl-history">
      <li>
        <button type="button" onClick={() => useDeckStore.getState().jumpTo(0)}>
          <span>Original</span>
        </button>
      </li>
      {items.map((it, k) => (
        <li key={it.id}>
          <button
            type="button"
            className={`${it.current ? 'is-current ' : ''}${it.undone ? 'is-undone' : ''}`}
            onClick={() => useDeckStore.getState().jumpTo(k + 1)}
          >
            <span>{it.label}</span>
            <time className="sl-muted">{new Date(it.timestamp).toLocaleTimeString()}</time>
          </button>
        </li>
      ))}
    </ol>
  );
}
