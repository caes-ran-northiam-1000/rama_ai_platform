import { memo, useLayoutEffect, useMemo, useRef } from 'react';
import {
  fillToCss,
  getAnimationSteps,
  getInitiallyHiddenIds,
  type AnimationItem,
} from '../core/selectors';
import type { ElementAnimation, Id, Size, Slide, SlideElement, Theme } from '../core/types';
import { useAssetResolver } from '../editor/assetCache';
import { ElementRenderer } from '../elements/ElementRenderer';
import { usePrefersReducedMotion } from './hooks';

export interface SlidePlayerProps {
  slide: Slide;
  theme: Theme;
  size: Size;
  /** How many animation steps have been revealed. Infinity = everything revealed. */
  step: number;
  /** Play the transition when `step` increases by one. Otherwise states snap. */
  animate?: boolean;
}

/**
 * Direction is the direction of travel: "up" flies in from below, "right" wipes
 * left-to-right. Elements are wrapped in a full-slide layer so transforms can
 * be animated without touching the element's own rotation and flip.
 */
function animationFrames(el: SlideElement, a: ElementAnimation, size: Size): Keyframe[] {
  const dir = a.direction ?? 'up';
  const l = el.x;
  const t = el.y;
  const r = size.w - (el.x + el.w);
  const b = size.h - (el.y + el.h);
  let from: Keyframe;
  let to: Keyframe;

  switch (a.effect) {
    case 'fade':
      from = { opacity: 0 };
      to = { opacity: 1 };
      break;
    case 'zoom':
      from = { opacity: 0, transform: 'scale(0)' };
      to = { opacity: 1, transform: 'scale(1)' };
      break;
    case 'spin':
      from = { opacity: 0, transform: 'rotate(-360deg) scale(0)' };
      to = { opacity: 1, transform: 'rotate(0deg) scale(1)' };
      break;
    case 'pop':
      from = { opacity: 0, transform: 'scale(0.3)', easing: 'cubic-bezier(.34, 1.56, .64, 1)' };
      to = { opacity: 1, transform: 'scale(1)' };
      break;
    case 'fly': {
      const dx = dir === 'left' ? size.w - el.x : dir === 'right' ? -(el.x + el.w) : 0;
      const dy = dir === 'up' ? size.h - el.y : dir === 'down' ? -(el.y + el.h) : 0;
      from = { transform: `translate(${dx}px, ${dy}px)` };
      to = { transform: 'translate(0px, 0px)' };
      break;
    }
    case 'wipe': {
      const inset = (T: number, R: number, B: number, L: number) => `inset(${T}px ${R}px ${B}px ${L}px)`;
      to = { clipPath: inset(t, r, b, l) };
      from = {
        clipPath:
          dir === 'right' ? inset(t, r + el.w, b, l)
          : dir === 'left' ? inset(t, r, b, l + el.w)
          : dir === 'down' ? inset(t, r, b + el.h, l)
          : inset(t + el.h, r, b, l),
      };
      break;
    }
  }
  return a.exit ? [to, from] : [from, to];
}

export const SlidePlayer = memo(function SlidePlayer({ slide, theme, size, step, animate = true }: SlidePlayerProps) {
  const resolve = useAssetResolver();
  const reduce = usePrefersReducedMotion();
  const steps = useMemo(() => getAnimationSteps(slide), [slide]);
  const initiallyHidden = useMemo(() => getInitiallyHiddenIds(slide), [slide]);
  const nodes = useRef(new Map<Id, HTMLDivElement>());
  const prevStep = useRef<number | null>(null);

  useLayoutEffect(() => {
    const target = Math.min(step, steps.length);
    const prev = prevStep.current;
    prevStep.current = target;

    const snap = (n: number) => {
      const visible = new Map<Id, boolean>();
      for (const el of slide.elements) if (el.animation) visible.set(el.id, !!el.animation.exit);
      for (let i = 0; i < n; i++) {
        for (const item of steps[i]!.items) visible.set(item.elementId, !item.animation.exit);
      }
      for (const [id, v] of visible) {
        const node = nodes.current.get(id);
        if (!node) continue;
        node.getAnimations().forEach((a) => a.cancel());
        node.style.visibility = v ? 'visible' : 'hidden';
      }
    };

    const play = (items: AnimationItem[]) => {
      let prevStart = 0;
      let prevEnd = 0;
      items.forEach((item, idx) => {
        const a = item.animation;
        const el = slide.elements.find((e) => e.id === item.elementId);
        const node = nodes.current.get(item.elementId);
        if (!el || !node) return;
        const start = idx === 0 ? 0 : a.trigger === 'after-previous' ? prevEnd : prevStart;
        const begin = start + a.delayMs;
        prevStart = start;
        prevEnd = begin + a.durationMs;

        node.style.visibility = 'visible';
        const anim = node.animate(animationFrames(el, a, size), {
          duration: reduce ? 0 : a.durationMs,
          delay: reduce ? 0 : begin,
          easing: a.exit ? 'ease-in' : 'ease-out',
          fill: 'both',
        });
        if (a.exit) {
          anim.finished.then(() => {
            node.style.visibility = 'hidden';
          }).catch(() => undefined);
        }
      });
    };

    if (animate && prev !== null && target === prev + 1) play(steps[target - 1]!.items);
    else snap(target);
  }, [step, steps, animate, slide, size, reduce]);

  return (
    <div
      data-slide-id={slide.id}
      style={{
        position: 'absolute',
        left: 0,
        top: 0,
        width: size.w,
        height: size.h,
        overflow: 'hidden',
        background: fillToCss(slide.background, theme, resolve),
      }}
    >
      {slide.elements.map((el) => {
        if (el.hidden) return null;
        if (!el.animation) return <ElementRenderer key={el.id} el={el} theme={theme} />;
        return (
          <div
            key={el.id}
            ref={(n) => {
              if (n) nodes.current.set(el.id, n);
              else nodes.current.delete(el.id);
            }}
            style={{
              position: 'absolute',
              left: 0,
              top: 0,
              width: size.w,
              height: size.h,
              pointerEvents: 'none',
              visibility: initiallyHidden.has(el.id) ? 'hidden' : 'visible',
              transformOrigin: `${el.x + el.w / 2}px ${el.y + el.h / 2}px`,
            }}
          >
            <ElementRenderer el={el} theme={theme} />
          </div>
        );
      })}
    </div>
  );
});
