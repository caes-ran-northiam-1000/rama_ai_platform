import { useEffect, useRef, useState } from 'react';
import type { Slideshow } from './useSlideshow';

export interface ShowShortcutHandlers {
  onExit?: () => void;
  onToggleFullscreen?: () => void;
  onOpenPresenter?: () => void;
  onToggleLaser?: () => void;
  onToggleHelp?: () => void;
}

export const SHOW_SHORTCUTS: { keys: string; action: string }[] = [
  { keys: '→ ↓ Space PageDown Enter N', action: 'Next step / slide' },
  { keys: '← ↑ Backspace PageUp', action: 'Previous step / slide' },
  { keys: 'Home / End', action: 'First / last slide' },
  { keys: '12 then Enter', action: 'Go to slide 12' },
  { keys: 'B or .', action: 'Black screen' },
  { keys: 'W or ,', action: 'White screen' },
  { keys: 'F', action: 'Fullscreen' },
  { keys: 'L', action: 'Laser pointer' },
  { keys: 'P', action: 'Open presenter console' },
  { keys: '?', action: 'This help' },
  { keys: 'Esc', action: 'Exit' },
];

const NEXT = new Set(['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'n', 'N']);
const PREV = new Set(['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace']);

/** Keyboard control for any slideshow view. Returns the pending "go to slide" digits. */
export function useShowShortcuts(show: Slideshow, handlers: ShowShortcutHandlers): string {
  const showRef = useRef(show);
  const hRef = useRef(handlers);
  showRef.current = show;
  hRef.current = handlers;
  const [jump, setJump] = useState('');
  const jumpRef = useRef('');
  const jumpTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const setBuffer = (v: string) => {
      jumpRef.current = v;
      setJump(v);
      clearTimeout(jumpTimer.current ?? undefined);
      if (v) jumpTimer.current = setTimeout(() => setBuffer(''), 2000);
    };

    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      const s = showRef.current;
      const h = hRef.current;

      if (/^[0-9]$/.test(e.key)) {
        setBuffer((jumpRef.current + e.key).slice(0, 4));
        return;
      }
      if (e.key === 'Enter' && jumpRef.current) {
        e.preventDefault();
        s.goToIndex(Math.max(0, parseInt(jumpRef.current, 10) - 1));
        setBuffer('');
        return;
      }

      if (e.key === ' ' && e.shiftKey) {
        e.preventDefault();
        s.prev();
      } else if (NEXT.has(e.key) || e.key === 'Enter') {
        e.preventDefault();
        s.next();
      } else if (PREV.has(e.key)) {
        e.preventDefault();
        s.prev();
      } else if (e.key === 'Home') {
        e.preventDefault();
        s.first();
      } else if (e.key === 'End') {
        e.preventDefault();
        s.last();
      } else if (e.key === 'b' || e.key === 'B' || e.key === '.') {
        s.toggleBlackout('black');
      } else if (e.key === 'w' || e.key === 'W' || e.key === ',') {
        s.toggleBlackout('white');
      } else if (e.key === 'f' || e.key === 'F') {
        h.onToggleFullscreen?.();
      } else if (e.key === 'l' || e.key === 'L') {
        h.onToggleLaser?.();
      } else if (e.key === 'p' || e.key === 'P') {
        h.onOpenPresenter?.();
      } else if (e.key === '?') {
        h.onToggleHelp?.();
      } else if (e.key === 'Escape') {
        if (jumpRef.current) setBuffer('');
        else h.onExit?.();
      }
    };

    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      clearTimeout(jumpTimer.current ?? undefined);
    };
  }, []);

  return jump;
}
