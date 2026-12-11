import { useCallback, useEffect, useRef } from 'react';

/** The subset of a pointer event the editor needs. Both DOM and React events satisfy it. */
export interface PointerLike {
  clientX: number;
  clientY: number;
  pointerId: number;
  button: number;
  pointerType: string;
  shiftKey: boolean;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  detail?: number;
}

export interface PointerDragHandlers {
  /** Fires immediately on press. */
  onDown?: (e: PointerLike) => void;
  /** Fires on every move once the pointer passes `threshold` px from the press point. */
  onMove?: (e: PointerEvent, origin: { x: number; y: number }) => void;
  /** Always fires exactly once on release or cancel. `moved` is true if onMove ever fired. */
  onUp?: (e: PointerEvent, moved: boolean) => void;
  /** Dead zone in screen px before a press becomes a drag. Default 3. */
  threshold?: number;
}

/**
 * Window-level pointer tracking for gestures. Only one drag is active at a time:
 * starting a new one cancels the previous one cleanly.
 */
export function usePointerDrag(): (start: PointerLike, handlers: PointerDragHandlers) => void {
  const stop = useRef<(() => void) | null>(null);

  useEffect(() => () => stop.current?.(), []);

  return useCallback((start: PointerLike, handlers: PointerDragHandlers) => {
    stop.current?.();

    const origin = { x: start.clientX, y: start.clientY };
    const threshold = handlers.threshold ?? 3;
    const pointerId = start.pointerId;
    let moved = false;

    handlers.onDown?.(start);

    const onMove = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      if (!moved && Math.hypot(ev.clientX - origin.x, ev.clientY - origin.y) < threshold) return;
      moved = true;
      handlers.onMove?.(ev, origin);
    };

    const cleanup = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
      stop.current = null;
    };

    const finish = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      cleanup();
      handlers.onUp?.(ev, moved);
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
    stop.current = cleanup;
  }, []);
}
