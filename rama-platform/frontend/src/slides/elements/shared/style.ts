import type { CSSProperties } from 'react';
import { resolveColor, resolveFont } from '../../core/selectors';
import type { ImageFilters, Shadow, SlideElement, Stroke, TextBody, Theme } from '../../core/types';

export const strokeCss = (s: Stroke, theme: Theme): string =>
  `${s.width}px ${s.style} ${resolveColor(s.color, theme)}`;

export function dashArray(style: Stroke['style'], width: number): string | undefined {
  if (style === 'dashed') return `${width * 4} ${width * 3}`;
  if (style === 'dotted') return `${width} ${width * 2}`;
  return undefined;
}

export function shadowCss(s: Shadow | undefined, theme: Theme): string | undefined {
  return s ? `${s.x}px ${s.y}px ${s.blur}px ${s.spread ?? 0}px ${resolveColor(s.color, theme)}` : undefined;
}

export function filtersCss(f?: ImageFilters): string | undefined {
  if (!f) return undefined;
  const parts: string[] = [];
  if (f.brightness !== undefined) parts.push(`brightness(${f.brightness})`);
  if (f.contrast !== undefined) parts.push(`contrast(${f.contrast})`);
  if (f.saturate !== undefined) parts.push(`saturate(${f.saturate})`);
  if (f.grayscale !== undefined) parts.push(`grayscale(${f.grayscale})`);
  if (f.blur !== undefined) parts.push(`blur(${f.blur}px)`);
  return parts.length ? parts.join(' ') : undefined;
}

/** Position, size, rotation, flip, opacity. Pointer events are owned by the canvas. */
export function boxStyle(el: SlideElement, theme: Theme, interactive: boolean): CSSProperties {
  return {
    position: 'absolute',
    left: el.x,
    top: el.y,
    width: el.w,
    height: el.h,
    boxSizing: 'border-box',
    transform: `rotate(${el.rotation}deg) scale(${el.flipX ? -1 : 1}, ${el.flipY ? -1 : 1})`,
    transformOrigin: '50% 50%',
    opacity: interactive && el.hidden ? el.opacity * 0.35 : el.opacity,
    boxShadow: shadowCss(el.shadow, theme),
    pointerEvents: 'none',
    userSelect: 'none',
  };
}

const VALIGN = { top: 'flex-start', middle: 'center', bottom: 'flex-end' } as const;

export function textContainerStyle(body: TextBody, theme: Theme): CSSProperties {
  const s = body.style;
  return {
    position: 'absolute',
    inset: 0,
    padding: body.padding,
    display: 'flex',
    flexDirection: 'column',
    justifyContent: VALIGN[s.verticalAlign],
    fontFamily: resolveFont(s.fontFamily, theme),
    fontSize: s.fontSize,
    fontWeight: s.fontWeight,
    color: resolveColor(s.color, theme),
    lineHeight: s.lineHeight,
    letterSpacing: s.letterSpacing,
    textAlign: s.align,
    whiteSpace: 'pre-wrap',
    overflowWrap: 'break-word',
  };
}
