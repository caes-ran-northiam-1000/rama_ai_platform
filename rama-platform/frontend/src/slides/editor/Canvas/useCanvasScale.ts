import { useLayoutEffect, type RefObject } from 'react';
import { scaleToFit } from '../../core/geometry';
import type { Size } from '../../core/types';
import { useUiStore } from '../../store';

/** Keeps uiStore.fitScale in sync with the container size so "fit" zoom works. */
export function useCanvasScale(containerRef: RefObject<HTMLElement | null>, content: Size, padding = 48): void {
  const { w, h } = content;

  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const apply = () => {
      const rect = el.getBoundingClientRect();
      const fit = scaleToFit({ w, h }, { w: rect.width, h: rect.height }, { padding });
      useUiStore.getState().setFitScale(fit);
    };

    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [containerRef, w, h, padding]);
}
