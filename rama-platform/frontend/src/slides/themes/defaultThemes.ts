import { DEFAULT_THEME } from '../core/factories';
import type { Theme, ThemeColors, ThemeFonts } from '../core/types';

const SANS = DEFAULT_THEME.fonts.body;
const MONO = DEFAULT_THEME.fonts.mono;
const SERIF = "'Iowan Old Style', 'Palatino Linotype', Palatino, Georgia, serif";
const ROUNDED = "ui-rounded, 'SF Pro Rounded', 'Nunito', system-ui, sans-serif";

const make = (id: string, name: string, colors: ThemeColors, fonts: Partial<ThemeFonts> = {}): Theme => ({
  id,
  name,
  colors,
  fonts: { heading: SANS, body: SANS, mono: MONO, ...fonts },
});

const MIDNIGHT = make('midnight', 'Midnight', {
  background: '#0f172a', surface: '#1e293b', text: '#f8fafc', mutedText: '#94a3b8',
  accent1: '#38bdf8', accent2: '#818cf8', accent3: '#34d399', accent4: '#fbbf24', accent5: '#f472b6', accent6: '#a78bfa',
});

const WARM = make(
  'warm',
  'Warm',
  {
    background: '#fffbeb', surface: '#fef3c7', text: '#451a03', mutedText: '#92400e',
    accent1: '#ea580c', accent2: '#d97706', accent3: '#65a30d', accent4: '#dc2626', accent5: '#9333ea', accent6: '#0891b2',
  },
  { heading: SERIF },
);

const FOREST = make('forest', 'Forest', {
  background: '#f0fdf4', surface: '#dcfce7', text: '#052e16', mutedText: '#3f6b52',
  accent1: '#16a34a', accent2: '#0d9488', accent3: '#ca8a04', accent4: '#ea580c', accent5: '#7c3aed', accent6: '#0284c7',
});

const OCEAN = make('ocean', 'Ocean', {
  background: '#082f49', surface: '#0c4a6e', text: '#f0f9ff', mutedText: '#7dd3fc',
  accent1: '#38bdf8', accent2: '#22d3ee', accent3: '#2dd4bf', accent4: '#facc15', accent5: '#fb7185', accent6: '#c084fc',
});

const ROSE = make(
  'rose',
  'Rose',
  {
    background: '#fff1f2', surface: '#ffe4e6', text: '#4c0519', mutedText: '#9d4b5c',
    accent1: '#e11d48', accent2: '#f97316', accent3: '#db2777', accent4: '#7c3aed', accent5: '#0891b2', accent6: '#65a30d',
  },
  { heading: ROUNDED, body: ROUNDED },
);

const PAPER = make(
  'paper',
  'Paper',
  {
    background: '#fafaf9', surface: '#f5f5f4', text: '#1c1917', mutedText: '#78716c',
    accent1: '#9a3412', accent2: '#854d0e', accent3: '#3f6212', accent4: '#155e75', accent5: '#6b21a8', accent6: '#9f1239',
  },
  { heading: SERIF, body: SERIF },
);

const GRAPHITE = make('graphite', 'Graphite', {
  background: '#ffffff', surface: '#f4f4f5', text: '#18181b', mutedText: '#71717a',
  accent1: '#18181b', accent2: '#52525b', accent3: '#a1a1aa', accent4: '#2563eb', accent5: '#dc2626', accent6: '#16a34a',
});

const HIGH_CONTRAST = make('high-contrast', 'High contrast', {
  background: '#000000', surface: '#111111', text: '#ffffff', mutedText: '#d4d4d4',
  accent1: '#ffff00', accent2: '#00ffff', accent3: '#00ff00', accent4: '#ff00ff', accent5: '#ff8000', accent6: '#ffffff',
});

export const THEME_PRESETS: readonly Theme[] = [
  DEFAULT_THEME, MIDNIGHT, WARM, FOREST, OCEAN, ROSE, PAPER, GRAPHITE, HIGH_CONTRAST,
];

export const getThemePreset = (id: string): Theme | undefined => THEME_PRESETS.find((t) => t.id === id);

/** The preset whose id and colors match exactly (used to highlight the active preset). */
export function findMatchingPreset(theme: Theme): Theme | undefined {
  return THEME_PRESETS.find(
    (p) => p.id === theme.id && (Object.keys(p.colors) as (keyof ThemeColors)[]).every((k) => p.colors[k] === theme.colors[k]),
  );
}
