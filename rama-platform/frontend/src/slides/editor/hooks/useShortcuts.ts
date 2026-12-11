import { useEffect, useRef } from 'react';
import { actions, useDeckStore, useUiStore, type Tool } from '../../store';

export interface ShortcutOptions {
  onSave?: () => void;
  onPresent?: (slideIndex: number) => void;
}

export const SHORTCUTS: { keys: string; action: string }[] = [
  { keys: '⌘/Ctrl + Z', action: 'Undo' },
  { keys: '⌘/Ctrl + Shift + Z', action: 'Redo' },
  { keys: '⌘/Ctrl + C / X / V', action: 'Copy / cut / paste' },
  { keys: '⌘/Ctrl + D', action: 'Duplicate' },
  { keys: '⌘/Ctrl + A', action: 'Select all' },
  { keys: '⌘/Ctrl + G / Shift + G', action: 'Group / ungroup' },
  { keys: '] / [', action: 'Bring forward / send backward' },
  { keys: 'Shift + ] / [', action: 'Bring to front / send to back' },
  { keys: 'Arrow keys', action: 'Nudge selection (Shift = 10px)' },
  { keys: 'Delete / Backspace', action: 'Delete selection' },
  { keys: 'Enter', action: 'Edit selected text' },
  { keys: 'Escape', action: 'Clear selection / exit text edit' },
  { keys: 'V / T / R / L / H', action: 'Select / text / shape / line / hand tool' },
  { keys: 'Space (hold)', action: 'Pan' },
  { keys: 'PageUp / PageDown', action: 'Previous / next slide' },
  { keys: '⌘/Ctrl + M', action: 'New slide' },
  { keys: '⌘/Ctrl + F', action: 'Find & replace' },
  { keys: '⌘/Ctrl + S', action: 'Save now' },
  { keys: '⌘/Ctrl + + / − / 0', action: 'Zoom in / out / fit' },
  { keys: 'F5', action: 'Present from current slide' },
];

const isEditable = (t: EventTarget | null): boolean => {
  if (!(t instanceof HTMLElement)) return false;
  return t.isContentEditable || t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT';
};

const isOpenDialog = () => useUiStore.getState().dialog !== null;

function slideIndex(): number {
  const ui = useUiStore.getState();
  return useDeckStore.getState().deck?.slides.findIndex((s) => s.id === ui.activeSlideId) ?? 0;
}

function stepSlide(dir: 1 | -1) {
  const deck = useDeckStore.getState().deck;
  if (!deck) return;
  const next = deck.slides[slideIndex() + dir];
  if (next) useUiStore.getState().setActiveSlide(next.id);
}

/** Global keyboard map for the editor. Text fields keep their native keys. */
export function useShortcuts(opts: ShortcutOptions): void {
  const optsRef = useRef(opts);
  optsRef.current = opts;

  useEffect(() => {
    let spaceTool: Tool | null = null;

    const onKeyDown = (e: KeyboardEvent) => {
      if (isOpenDialog()) return;
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const ui = useUiStore.getState();
      const typing = !!ui.editingElementId || isEditable(e.target);

      // Always available, even while typing.
      if (mod && key === 's') {
        e.preventDefault();
        optsRef.current.onSave?.();
        return;
      }
      if (mod && key === 'f') {
        e.preventDefault();
        ui.openDialog('search');
        return;
      }
      if (key === 'F5') {
        e.preventDefault();
        optsRef.current.onPresent?.(slideIndex());
        return;
      }
      if (typing) return;

      if (mod) {
        switch (key) {
          case 'z':
            e.preventDefault();
            if (e.shiftKey) useDeckStore.getState().redo();
            else useDeckStore.getState().undo();
            return;
          case 'y':
            e.preventDefault();
            useDeckStore.getState().redo();
            return;
          case 'c':
            actions.elements.copyElements();
            return;
          case 'x':
            e.preventDefault();
            actions.elements.cutElements();
            return;
          case 'v':
            e.preventDefault();
            actions.elements.pasteElements({ inPlace: e.shiftKey });
            return;
          case 'd':
            e.preventDefault();
            actions.elements.duplicateElements();
            return;
          case 'a':
            e.preventDefault();
            actions.elements.selectAll();
            return;
          case 'g':
            e.preventDefault();
            if (e.shiftKey) actions.elements.ungroup();
            else actions.elements.group();
            return;
          case ']':
            e.preventDefault();
            actions.elements.reorder(e.shiftKey ? 'front' : 'forward');
            return;
          case '[':
            e.preventDefault();
            actions.elements.reorder(e.shiftKey ? 'back' : 'backward');
            return;
          case '=':
          case '+':
            e.preventDefault();
            ui.zoomIn();
            return;
          case '-':
            e.preventDefault();
            ui.zoomOut();
            return;
          case '0':
            e.preventDefault();
            ui.setZoom('fit');
            return;
          case 'm':
            e.preventDefault();
            actions.slides.addSlide({ template: 'title-content' });
            return;
        }
        return;
      }

      switch (e.key) {
        case 'Delete':
        case 'Backspace':
          if (ui.selectedIds.length) {
            e.preventDefault();
            actions.elements.deleteElements();
          }
          return;
        case 'ArrowLeft':
        case 'ArrowRight':
        case 'ArrowUp':
        case 'ArrowDown': {
          const step = e.shiftKey ? 10 : 1;
          const dx = e.key === 'ArrowLeft' ? -step : e.key === 'ArrowRight' ? step : 0;
          const dy = e.key === 'ArrowUp' ? -step : e.key === 'ArrowDown' ? step : 0;
          e.preventDefault();
          if (ui.selectedIds.length) actions.elements.nudge(dx, dy);
          else if (dx || dy) stepSlide(dx > 0 || dy > 0 ? 1 : -1);
          return;
        }
        case 'Enter': {
          const deck = useDeckStore.getState().deck;
          const slide = deck?.slides.find((s) => s.id === ui.activeSlideId);
          const el = slide?.elements.find((x) => x.id === ui.selectedIds[0]);
          if (ui.selectedIds.length === 1 && el && (el.type === 'text' || (el.type === 'shape' && el.body))) {
            e.preventDefault();
            ui.setEditing(el.id);
          }
          return;
        }
        case 'Escape':
          e.preventDefault();
          if (ui.selectedIds.length) ui.clearSelection();
          else if (ui.tool !== 'select') ui.setTool('select');
          return;
        case 'PageDown':
          e.preventDefault();
          stepSlide(1);
          return;
        case 'PageUp':
          e.preventDefault();
          stepSlide(-1);
          return;
        case ' ':
          if (spaceTool === null && ui.tool !== 'hand') {
            e.preventDefault();
            spaceTool = ui.tool;
            ui.setTool('hand');
          }
          return;
        case 'v':
          ui.setTool('select');
          return;
        case 't':
          ui.setTool('text');
          return;
        case 'r':
          ui.setTool('shape');
          return;
        case 'l':
          ui.setTool('line');
          return;
        case 'h':
          ui.setTool('hand');
          return;
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (e.key === ' ' && spaceTool !== null) {
        useUiStore.getState().setTool(spaceTool);
        spaceTool = null;
      }
    };

    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    };
  }, []);
}
