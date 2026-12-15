import { useRef, useId } from 'react';
import { useFocusTrap } from '../lib/useFocusTrap';

interface ShortcutHelpProps {
  open: boolean;
  onClose: () => void;
}

const SHORTCUTS: { keys: string[]; action: string }[] = [
  { keys: ['/'], action: 'Search reminders' },
  { keys: ['n'], action: 'New reminder in the first visible list' },
  { keys: ['Shift', 'N'], action: 'New list' },
  { keys: ['['], action: 'Toggle the sidebar' },
  { keys: ['?'], action: 'Show this help' },
  { keys: ['Space'], action: 'Acknowledge or un-acknowledge the focused reminder' },
  { keys: ['p'], action: 'Pin or unpin the focused reminder' },
  { keys: ['e'], action: 'Edit the focused reminder' },
  { keys: ['Delete'], action: 'Delete the focused reminder (undo is offered)' },
  { keys: ['Alt', '↑ / ↓'], action: 'Move a reminder within its list' },
  { keys: ['Alt', '← / →'], action: 'Move a reminder to the adjacent list' },
  { keys: ['Enter'], action: 'Save a new or edited reminder (Shift+Enter adds a line)' },
  { keys: ['Esc'], action: 'Close a dialog or cancel an edit' },
];

export function ShortcutHelp({ open, onClose }: ShortcutHelpProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useFocusTrap(dialogRef, open);

  if (!open) return null;

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={dialogRef}
        className="dialog dialog--help"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={(e) => {
          if (e.key === 'Escape') onClose();
        }}
      >
        <h2 id={titleId}>Keyboard shortcuts</h2>
        <dl className="shortcut-list">
          {SHORTCUTS.map((s) => (
            <div key={s.action} className="shortcut-list__row">
              <dt>
                {s.keys.map((k) => (
                  <kbd key={k}>{k}</kbd>
                ))}
              </dt>
              <dd>{s.action}</dd>
            </div>
          ))}
        </dl>
        <div className="dialog__actions">
          <button autoFocus className="btn btn--ghost" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
