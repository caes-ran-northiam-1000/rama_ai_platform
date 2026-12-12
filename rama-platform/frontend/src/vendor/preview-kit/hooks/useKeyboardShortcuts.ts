import { useEffect } from "react";

export interface KeyboardShortcut {
  key: string;
  handler: (event: KeyboardEvent) => void;
  ctrl?: boolean;
  meta?: boolean;
  shift?: boolean;
  alt?: boolean;
  preventDefault?: boolean;
  allowInInputs?: boolean;
}

/** Registers scoped keyboard shortcuts and removes every listener on cleanup. */
export function useKeyboardShortcuts(shortcuts: readonly KeyboardShortcut[], enabled = true): void {
  useEffect(() => {
    if (!enabled || typeof window === "undefined") return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target;
      const isTyping = target instanceof HTMLElement && (
        target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
      );
      for (const shortcut of shortcuts) {
        if (isTyping && !shortcut.allowInInputs) continue;
        if (event.key.toLowerCase() !== shortcut.key.toLowerCase()) continue;
        if (Boolean(event.ctrlKey) !== Boolean(shortcut.ctrl)) continue;
        if (Boolean(event.metaKey) !== Boolean(shortcut.meta)) continue;
        if (Boolean(event.shiftKey) !== Boolean(shortcut.shift)) continue;
        if (Boolean(event.altKey) !== Boolean(shortcut.alt)) continue;
        if (shortcut.preventDefault !== false) event.preventDefault();
        shortcut.handler(event);
        break;
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [shortcuts, enabled]);
}
