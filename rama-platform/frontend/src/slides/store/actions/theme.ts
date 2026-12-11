import { DEFAULT_THEME } from '../../core/factories';
import type { Theme, ThemeColors, ThemeFonts } from '../../core/types';
import type { ActionContext, Mutation } from './types';

/** Replaces the whole theme (applying a preset). Colors like "@accent1" restyle the deck instantly. */
export function setTheme(_ctx: ActionContext, theme: Theme): Mutation {
  const next = structuredClone(theme);
  return {
    label: 'Change theme',
    recipe(d) {
      d.theme = next;
    },
  };
}

export function resetTheme(ctx: ActionContext): Mutation {
  return setTheme(ctx, DEFAULT_THEME);
}

/** Merges into theme colors. Dragging a color picker collapses into one undo step. */
export function updateThemeColors(_ctx: ActionContext, colors: Partial<ThemeColors>): Mutation {
  return {
    label: 'Edit theme colors',
    mergeKey: 'theme-colors',
    mergeWindowMs: 800,
    recipe(d) {
      for (const [token, value] of Object.entries(colors)) {
        if (typeof value === 'string' && value) d.theme.colors[token as keyof ThemeColors] = value;
      }
    },
  };
}

export function updateThemeFonts(_ctx: ActionContext, fonts: Partial<ThemeFonts>): Mutation {
  return {
    label: 'Edit theme fonts',
    mergeKey: 'theme-fonts',
    mergeWindowMs: 800,
    recipe(d) {
      for (const [token, value] of Object.entries(fonts)) {
        if (typeof value === 'string' && value) d.theme.fonts[token as keyof ThemeFonts] = value;
      }
    },
  };
}

export function renameTheme(_ctx: ActionContext, name: string): Mutation | null {
  const trimmed = name.trim().slice(0, 200);
  if (!trimmed) return null;
  return {
    label: 'Rename theme',
    mergeKey: 'theme-name',
    mergeWindowMs: 1500,
    recipe(d) {
      d.theme.name = trimmed;
    },
  };
}
