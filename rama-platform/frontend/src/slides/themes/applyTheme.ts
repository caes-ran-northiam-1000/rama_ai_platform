import { createId } from '../core/factories';
import { collectFonts, resolveColor, resolveFont } from '../core/selectors';
import {
  THEME_COLOR_TOKENS,
  THEME_FONT_TOKENS,
  type Deck,
  type Fill,
  type Theme,
  type ThemeColors,
  type ThemeFonts,
} from '../core/types';

/* ───────────── color math ───────────── */

export interface Hsl { h: number; s: number; l: number }
type Rgb = [number, number, number];

export function parseHex(input: string): Rgb | null {
  const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(input.trim());
  if (!m) return null;
  let hex = m[1]!;
  if (hex.length === 3) hex = hex.split('').map((c) => c + c).join('');
  const n = parseInt(hex, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

export const toHex = (r: number, g: number, b: number): string =>
  `#${[r, g, b].map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, '0')).join('')}`;

export function hexToHsl(hex: string): Hsl | null {
  const rgb = parseHex(hex);
  if (!rgb) return null;
  const [r, g, b] = rgb.map((v) => v / 255) as Rgb;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) / 2;
  const d = max - min;
  if (d === 0) return { h: 0, s: 0, l: l * 100 };
  const s = d / (1 - Math.abs(2 * l - 1));
  let h: number;
  if (max === r) h = ((g - b) / d) % 6;
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  return { h: (h * 60 + 360) % 360, s: s * 100, l: l * 100 };
}

export function hslToHex({ h, s, l }: Hsl): string {
  const hh = ((h % 360) + 360) % 360;
  const S = Math.min(100, Math.max(0, s)) / 100;
  const L = Math.min(100, Math.max(0, l)) / 100;
  const a = S * Math.min(L, 1 - L);
  const k = (n: number) => (n + hh / 30) % 12;
  const f = (n: number) => L - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  return toHex(f(0) * 255, f(8) * 255, f(4) * 255);
}

export function relativeLuminance(hex: string): number | null {
  const rgb = parseHex(hex);
  if (!rgb) return null;
  const lin = (c: number) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
}

/** WCAG contrast ratio (1..21), or null if either color isn't a hex value. */
export function getContrastRatio(a: string, b: string): number | null {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  if (la === null || lb === null) return null;
  const [hi, lo] = la >= lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

export const isDarkColor = (hex: string): boolean => (relativeLuminance(hex) ?? 1) < 0.4;
export const isDarkTheme = (theme: Theme): boolean => isDarkColor(theme.colors.background);

/* ───────────── generating & checking themes ───────────── */

export interface GenerateThemeOptions {
  name: string;
  accent: string;
  mode?: 'light' | 'dark';
  fonts?: Partial<ThemeFonts>;
  id?: string;
}

/** Builds a complete, coherent theme from one accent color. */
export function generateTheme({ name, accent, mode = 'light', fonts, id }: GenerateThemeOptions): Theme {
  const base = hexToHsl(accent) ?? { h: 245, s: 70, l: 55 };
  const dark = mode === 'dark';
  const s = Math.min(85, Math.max(55, base.s));
  const l = dark ? Math.max(60, Math.min(72, base.l + 8)) : Math.max(40, Math.min(52, base.l));
  const swatch = (offset: number) => hslToHex({ h: base.h + offset, s, l });

  const colors: ThemeColors = dark
    ? {
        background: hslToHex({ h: base.h, s: 35, l: 9 }),
        surface: hslToHex({ h: base.h, s: 30, l: 15 }),
        text: hslToHex({ h: base.h, s: 20, l: 96 }),
        mutedText: hslToHex({ h: base.h, s: 15, l: 68 }),
        accent1: swatch(0), accent2: swatch(35), accent3: swatch(150), accent4: swatch(200), accent5: swatch(280), accent6: swatch(330),
      }
    : {
        background: '#ffffff',
        surface: hslToHex({ h: base.h, s: 30, l: 96 }),
        text: hslToHex({ h: base.h, s: 35, l: 12 }),
        mutedText: hslToHex({ h: base.h, s: 12, l: 42 }),
        accent1: swatch(0), accent2: swatch(35), accent3: swatch(150), accent4: swatch(200), accent5: swatch(280), accent6: swatch(330),
      };

  return {
    id: id ?? createId(),
    name,
    colors,
    fonts: {
      heading: fonts?.heading ?? "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
      body: fonts?.body ?? "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
      mono: fonts?.mono ?? "ui-monospace, 'SF Mono', Menlo, Consolas, monospace",
    },
  };
}

export interface ContrastIssue {
  foreground: string;
  background: string;
  ratio: number;
  required: number;
  ok: boolean;
}

/** Checks the pairs that matter most for readability. Non-hex colors are skipped. */
export function checkThemeContrast(theme: Theme): ContrastIssue[] {
  const c = theme.colors;
  const pairs: [keyof ThemeColors, keyof ThemeColors, number][] = [
    ['text', 'background', 4.5],
    ['text', 'surface', 4.5],
    ['mutedText', 'background', 4.5],
    ['accent1', 'background', 3],
    ['accent2', 'background', 3],
  ];
  const out: ContrastIssue[] = [];
  for (const [fg, bg, required] of pairs) {
    const ratio = getContrastRatio(c[fg], c[bg]);
    if (ratio !== null) out.push({ foreground: fg, background: bg, ratio, required, ok: ratio >= required });
  }
  return out;
}

/* ───────────── CSS variables ───────────── */

const kebab = (s: string): string => s.replace(/([A-Z])/g, '-$1').toLowerCase();

/** { "--slide-color-accent1": "#4f46e5", "--slide-font-heading": "..." } */
export function themeToCssVars(theme: Theme, prefix = '--slide'): Record<string, string> {
  const out: Record<string, string> = {};
  for (const t of THEME_COLOR_TOKENS) out[`${prefix}-color-${kebab(t)}`] = theme.colors[t];
  for (const t of THEME_FONT_TOKENS) out[`${prefix}-font-${kebab(t)}`] = theme.fonts[t];
  return out;
}

/** Sets theme variables on an element (e.g. the editor root). Returns a cleanup function. */
export function applyThemeVars(target: HTMLElement, theme: Theme, prefix = '--slide'): () => void {
  const vars = themeToCssVars(theme, prefix);
  for (const [k, v] of Object.entries(vars)) target.style.setProperty(k, v);
  target.style.colorScheme = isDarkTheme(theme) ? 'dark' : 'light';
  return () => {
    for (const k of Object.keys(vars)) target.style.removeProperty(k);
    target.style.removeProperty('color-scheme');
  };
}

/* ───────────── baking & fonts ───────────── */

/**
 * Replaces every "@token" color and font with its literal value. Use before exporting
 * to formats that don't understand theme references (PPTX, PDF, standalone HTML).
 * Pure: returns a new deck.
 */
export function bakeTheme(deck: Deck): Deck {
  const out = structuredClone(deck);
  const theme = out.theme;
  const color = (v: string) => resolveColor(v, theme);
  const font = (v: string) => resolveFont(v, theme);
  const fill = (f: Fill) => {
    if (f.type === 'solid') f.color = color(f.color);
    else if (f.type === 'gradient') for (const s of f.stops) s.color = color(s.color);
  };

  for (const slide of out.slides) {
    fill(slide.background);
    for (const el of slide.elements) {
      if ('fill' in el) fill(el.fill);
      if (el.stroke) el.stroke.color = color(el.stroke.color);
      if (el.shadow) el.shadow.color = color(el.shadow.color);
      if ((el.type === 'text' || el.type === 'shape') && el.body) {
        el.body.style.color = color(el.body.style.color);
        el.body.style.fontFamily = font(el.body.style.fontFamily);
        for (const p of el.body.paragraphs) {
          for (const r of p.runs) {
            if (r.color) r.color = color(r.color);
            if (r.highlight) r.highlight = color(r.highlight);
            if (r.fontFamily) r.fontFamily = font(r.fontFamily);
          }
        }
      }
    }
  }
  return out;
}

/** Waits (up to timeoutMs) for the deck's primary font families to load. Never rejects. */
export async function ensureDeckFonts(deck: Deck, timeoutMs = 1500): Promise<void> {
  if (typeof document === 'undefined' || !document.fonts) return;
  const loads = [...collectFonts(deck)].map((family) =>
    document.fonts.load(`16px "${family}"`).catch(() => []),
  );
  await Promise.race([
    Promise.allSettled(loads),
    new Promise<void>((resolve) => setTimeout(resolve, timeoutMs)),
  ]);
}

export function themesEqual(a: Theme, b: Theme): boolean {
  return (
    THEME_COLOR_TOKENS.every((k) => a.colors[k] === b.colors[k]) &&
    THEME_FONT_TOKENS.every((k) => a.fonts[k] === b.fonts[k])
  );
}
