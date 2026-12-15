import { useEffect, useRef } from 'react';

export type ShortcutMap = Record<string, (event: KeyboardEvent) => void>;

const NON_TEXT_INPUT_TYPES = new Set([
  'checkbox',
  'radio',
  'button',
  'submit',
  'reset',
  'range',
  'color',
  'file',
]);

/** True when keystrokes should be typed into the target rather than treated as shortcuts. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLInputElement) return !NON_TEXT_INPUT_TYPES.has(target.type);
  return false;
}

/**
 * Registers global single-key shortcuts. Keys are matched case-insensitively. A binding
 * named "shift+x" is tried first when Shift is held, then the plain key. Shortcuts are
 * ignored while typing and when Alt, Ctrl or Meta is held.
 */
export function useShortcuts(map: ShortcutMap): void {
  const latest = useRef(map);

  useEffect(() => {
    latest.current = map;
  }, [map]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
      if (isTypingTarget(event.target)) return;
      const key = event.key.toLowerCase();
      const handler =
        (event.shiftKey ? latest.current[`shift+${key}`] : undefined) ?? latest.current[key];
      if (!handler) return;
      event.preventDefault();
      handler(event);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);
}
