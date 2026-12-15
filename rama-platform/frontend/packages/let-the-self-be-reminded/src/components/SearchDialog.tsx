import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { useListStore } from '../features/lists/listStore';
import { useReminderStore } from '../features/reminders/reminderStore';
import { searchReminders } from '../features/reminders/selectors';
import { useViewStore } from '../features/views/viewStore';
import { useFocusTrap } from '../lib/useFocusTrap';

interface SearchDialogProps {
  open: boolean;
  onClose: () => void;
}

export function SearchDialog({ open, onClose }: SearchDialogProps) {
  const [query, setQuery] = useState('');
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const lists = useListStore((s) => s.lists);
  const reminders = useReminderStore((s) => s.reminders);
  const setView = useViewStore((s) => s.setView);
  const requestFocus = useViewStore((s) => s.requestFocus);

  const results = useMemo(
    () => (open ? searchReminders(Object.values(reminders), lists, query) : []),
    [open, reminders, lists, query],
  );

  useFocusTrap(dialogRef, open);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  if (!open) return null;

  const close = () => {
    setQuery('');
    onClose();
  };

  const choose = (reminderId: string) => {
    setView({ type: 'all' });
    requestFocus(reminderId);
    close();
  };

  return (
    <div
      className="overlay overlay--top"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div
        ref={dialogRef}
        className="dialog dialog--search"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.stopPropagation();
            close();
          }
        }}
      >
        <h2 id={titleId} className="sr-only">
          Search reminders
        </h2>
        <div className="search-field">
          <Search size={18} aria-hidden="true" />
          <input
            ref={inputRef}
            className="search-field__input"
            type="search"
            aria-label="Search reminders"
            placeholder="Search reminders"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        <ul className="search-results">
          {query.trim() && results.length === 0 && (
            <li className="search-empty">Nothing matches. Try a shorter phrase.</li>
          )}
          {results.map(({ reminder, listName }) => (
            <li key={reminder.id}>
              <button className="search-result" onClick={() => choose(reminder.id)}>
                <span className="search-result__text">{reminder.text}</span>
                <span className="search-result__list">{listName}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
