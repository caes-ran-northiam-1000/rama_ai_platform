import './richText.css';
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { resolveColor, resolveFont } from '../../core/selectors';
import type { Id, Paragraph, Size, TextBody, TextMarks, TextRun, Theme } from '../../core/types';
import { textContainerStyle } from './style';
import { safeLinkHref } from './safeLink';

const BULLETS = ['•', '◦', '▪'] as const;

/* ───────────── styles ───────────── */

export function runStyle(run: TextRun, theme: Theme): CSSProperties {
  return {
    fontWeight: run.fontWeight ?? (run.bold ? 700 : undefined),
    fontStyle: run.italic ? 'italic' : undefined,
    textDecoration:
      [run.underline && 'underline', run.strike && 'line-through'].filter(Boolean).join(' ') || undefined,
    color: run.color ? resolveColor(run.color, theme) : undefined,
    backgroundColor: run.highlight ? resolveColor(run.highlight, theme) : undefined,
    fontFamily: run.fontFamily ? resolveFont(run.fontFamily, theme) : undefined,
    fontSize: run.fontSize,
    letterSpacing: run.letterSpacing,
    verticalAlign: run.superscript ? 'super' : run.subscript ? 'sub' : undefined,
  };
}

export function paragraphBoxStyle(p: Paragraph, base: TextBody['style']): CSSProperties {
  const level = p.level ?? 0;
  const list = !!p.list && p.list !== 'none';
  return {
    textAlign: p.align ?? base.align,
    lineHeight: p.lineHeight ?? base.lineHeight,
    marginTop: p.spaceBefore,
    marginBottom: p.spaceAfter,
    paddingLeft: list ? `${(level + 1) * 1.6}em` : level ? `${level * 1.6}em` : undefined,
    textIndent: list ? '-1.6em' : undefined,
  };
}

/** Assigns 1., 2., 3. per list level; any non-numbered paragraph resets the counters. */
function numberParagraphs(paragraphs: readonly Paragraph[]): (string | undefined)[] {
  const out: (string | undefined)[] = [];
  const counters: number[] = [];
  for (const p of paragraphs) {
    if (p.list === 'number') {
      const lvl = p.level ?? 0;
      counters.length = lvl + 1;
      counters[lvl] = (counters[lvl] ?? 0) + 1;
      out.push(`${counters[lvl]}.`);
    } else {
      counters.length = 0;
      out.push(undefined);
    }
  }
  return out;
}

/* ───────────── static view ───────────── */

function RunView({ run, theme }: { run: TextRun; theme: Theme }) {
  const style = runStyle(run, theme);
  const href = safeLinkHref(run.link);
  if (href) {
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        onClick={(event) => event.stopPropagation()}
        style={{ ...style, color: style.color ?? 'inherit', pointerEvents: 'auto', cursor: 'pointer' }}
      >
        {run.text}
      </a>
    );
  }
  return <span style={style}>{run.text}</span>;
}

function ParagraphView({ p, base, theme, number }: { p: Paragraph; base: TextBody['style']; theme: Theme; number?: string }) {
  const level = p.level ?? 0;
  const list = p.list && p.list !== 'none' ? p.list : null;
  const marker = list === 'number' ? number : list === 'bullet' ? BULLETS[Math.min(level, BULLETS.length - 1)] : null;
  return (
    <div style={paragraphBoxStyle(p, base)}>
      {marker && (
        <span aria-hidden style={{ display: 'inline-block', width: '1.6em', textIndent: 0 }}>
          {marker}
        </span>
      )}
      {p.runs.length ? p.runs.map((r, i) => <RunView key={i} run={r} theme={theme} />) : <br />}
    </div>
  );
}

/** Static text. With autoFit "shrink" the content is scaled down until it fits the box. */
export function TextView({ body, theme, box }: { body: TextBody; theme: Theme; box: Size }) {
  const numbers = useMemo(() => numberParagraphs(body.paragraphs), [body.paragraphs]);
  const outer = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState<{ k: number; w: number; h: number } | null>(null);
  const shrink = body.autoFit === 'shrink';

  useLayoutEffect(() => {
    if (!shrink) {
      setFit(null);
      return;
    }
    const o = outer.current;
    const i = inner.current;
    if (!o || !i) return;
    const availW = Math.max(1, o.clientWidth - body.padding * 2);
    const availH = Math.max(1, o.clientHeight - body.padding * 2);
    let k = 1;
    for (let n = 0; n < 5; n++) {
      i.style.width = `${availW / k}px`;
      i.style.height = 'auto';
      const h = i.offsetHeight * k;
      if (h <= availH + 0.5) break;
      k = Math.max(0.1, k * (availH / h) * 0.985);
    }
    // Restore what React last rendered so its style diffing stays correct.
    i.style.width = `${availW / k}px`;
    i.style.height = `${availH / k}px`;
    setFit((prev) => (prev && Math.abs(prev.k - k) < 0.001 && prev.w === availW && prev.h === availH ? prev : { k, w: availW, h: availH }));
  }, [shrink, body, box.w, box.h, theme]);

  const content = body.paragraphs.map((p, i) => (
    <ParagraphView key={i} p={p} base={body.style} theme={theme} number={numbers[i]} />
  ));

  if (!shrink) return <div style={textContainerStyle(body, theme)}>{content}</div>;

  return (
    <div ref={outer} style={{ position: 'absolute', inset: 0, padding: body.padding, overflow: 'hidden' }}>
      <div
        ref={inner}
        style={{
          ...textContainerStyle(body, theme),
          position: 'relative',
          inset: 'auto',
          padding: 0,
          width: fit ? fit.w / fit.k : '100%',
          height: fit ? fit.h / fit.k : '100%',
          transform: fit ? `scale(${fit.k})` : undefined,
          transformOrigin: '0 0',
        }}
      >
        {content}
      </div>
    </div>
  );
}

/* ───────────── model <-> editable HTML ───────────── */

const UNITLESS = new Set(['fontWeight', 'lineHeight', 'opacity']);

function cssText(style: CSSProperties): string {
  return Object.entries(style)
    .filter(([, v]) => v !== undefined && v !== '')
    .map(([k, v]) => {
      const prop = k.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
      const value = typeof v === 'number' && !UNITLESS.has(k) ? `${v}px` : String(v);
      return `${prop}:${value}`;
    })
    .join(';');
}

const esc = (s: string): string =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

/**
 * Each paragraph is a <div class="sl-p" data-p="{props}"> and each run a
 * <span data-m="{marks}">. The data attributes are what make the round trip lossless.
 */
export function bodyToHtml(body: TextBody, theme: Theme): string {
  return body.paragraphs
    .map((p) => {
      const { runs, ...props } = p;
      const list = p.list && p.list !== 'none' ? ` data-list="${p.list}"` : '';
      const inner = runs.length
        ? runs
            .map((r) => {
              const { text, ...marks } = r;
              return `<span data-m="${esc(JSON.stringify(marks))}" style="${esc(cssText(runStyle(r, theme)))}">${esc(text)}</span>`;
            })
            .join('')
        : '<br>';
      return `<div class="sl-p" data-p="${esc(JSON.stringify(props))}"${list} style="${esc(cssText(paragraphBoxStyle(p, body.style)))}">${inner}</div>`;
    })
    .join('');
}

const TAG_MARKS: Record<string, Partial<TextMarks>> = {
  B: { bold: true }, STRONG: { bold: true },
  I: { italic: true }, EM: { italic: true },
  U: { underline: true },
  S: { strike: true }, STRIKE: { strike: true }, DEL: { strike: true },
  SUP: { superscript: true }, SUB: { subscript: true },
};

function parseJson<T extends object>(s: string | undefined): T {
  if (!s) return {} as T;
  try {
    const v: unknown = JSON.parse(s);
    return v && typeof v === 'object' ? (v as T) : ({} as T);
  } catch {
    return {} as T;
  }
}

function collectRuns(node: Node, marks: Partial<TextMarks>, out: TextRun[]): void {
  node.childNodes.forEach((child) => {
    if (child.nodeType === Node.TEXT_NODE) {
      const text = (child.textContent ?? '').replace(/\u00a0/g, ' ');
      if (text) out.push({ ...marks, text });
      return;
    }
    if (!(child instanceof HTMLElement) || child.tagName === 'BR') return;
    let next = marks;
    if (child.dataset.m) next = { ...next, ...parseJson<Partial<TextMarks>>(child.dataset.m) };
    const tag = TAG_MARKS[child.tagName];
    if (tag) next = { ...next, ...tag };
    collectRuns(child, next, out);
  });
}

const markKey = (r: TextRun): string => {
  const { text: _text, ...m } = r;
  return JSON.stringify(m);
};

function mergeRuns(runs: TextRun[]): TextRun[] {
  const out: TextRun[] = [];
  for (const r of runs) {
    const last = out[out.length - 1];
    if (last && markKey(last) === markKey(r)) last.text += r.text;
    else out.push({ ...r });
  }
  return out.filter((r) => r.text !== '');
}

function blockToParagraph(node: HTMLElement): Paragraph {
  const props = parseJson<Omit<Paragraph, 'runs'>>(node.dataset.p);
  const runs: TextRun[] = [];
  collectRuns(node, {}, runs);
  return { ...props, runs: mergeRuns(runs) };
}

/** Reads the edited DOM back into a TextBody. Browser-inserted <b>, <i>, <u> become marks. */
export function htmlToBody(root: HTMLElement, body: TextBody): TextBody {
  const paragraphs: Paragraph[] = [];
  let loose: Node[] = [];
  const flush = () => {
    if (!loose.length) return;
    const wrap = document.createElement('div');
    loose.forEach((n) => wrap.appendChild(n.cloneNode(true)));
    paragraphs.push(blockToParagraph(wrap));
    loose = [];
  };
  root.childNodes.forEach((node) => {
    if (node instanceof HTMLElement && /^(DIV|P)$/.test(node.tagName)) {
      flush();
      paragraphs.push(blockToParagraph(node));
    } else {
      loose.push(node);
    }
  });
  flush();
  return { ...body, paragraphs: paragraphs.length ? paragraphs : [{ runs: [] }] };
}

/* ───────────── inline editing ───────────── */

function EditableText({
  id,
  body,
  theme,
  onCommit,
  onEnd,
}: {
  id: Id;
  body: TextBody;
  theme: Theme;
  onCommit?: (id: Id, body: TextBody) => void;
  onEnd?: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const initialHtml = useRef(bodyToHtml(body, theme));
  const initialSig = useRef(JSON.stringify(body.paragraphs));
  const done = useRef(false);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.innerHTML = initialHtml.current;
    el.focus();
    const range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(range);
  }, []);

  const finish = (commit: boolean) => {
    if (done.current) return;
    done.current = true;
    const el = ref.current;
    if (commit && el && onCommit) {
      const next = htmlToBody(el, body);
      if (JSON.stringify(next.paragraphs) !== initialSig.current) onCommit(id, next);
    }
    onEnd?.();
  };

  return (
    <div
      ref={ref}
      className="sl-rich"
      role="textbox"
      aria-multiline="true"
      contentEditable
      suppressContentEditableWarning
      data-editing="true"
      spellCheck={false}
      onBlur={() => finish(true)}
      onPaste={(e) => {
        e.preventDefault();
        document.execCommand('insertText', false, e.clipboardData.getData('text/plain'));
      }}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Escape' || ((e.metaKey || e.ctrlKey) && e.key === 'Enter')) {
          e.preventDefault();
          finish(true);
        }
      }}
      style={{ ...textContainerStyle(body, theme), pointerEvents: 'auto', userSelect: 'text', cursor: 'text' }}
    />
  );
}

/** The text layer of a text box or shape: static, or editable while `editing`. */
export function BodyLayer({
  id,
  body,
  theme,
  editing,
  box,
  onCommit,
  onEnd,
}: {
  id: Id;
  body: TextBody | undefined;
  theme: Theme;
  editing: boolean;
  box: Size;
  onCommit?: (id: Id, body: TextBody) => void;
  onEnd?: () => void;
}) {
  useEffect(() => undefined, []);
  if (!body) return null;
  if (editing) return <EditableText id={id} body={body} theme={theme} onCommit={onCommit} onEnd={onEnd} />;
  return <TextView body={body} theme={theme} box={box} />;
}
