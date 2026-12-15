import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { CSS } from '@dnd-kit/utilities';
import { useSortable } from '@dnd-kit/sortable';
import { GripVertical, Pencil, Star, Trash2 } from 'lucide-react';
import { useListStore } from '../features/lists/listStore';
import { MAX_REMINDER_LENGTH, useReminderStore } from '../features/reminders/reminderStore';
import { isAcknowledged } from '../features/reminders/selectors';
import type { Reminder } from '../features/reminders/types';
import { useViewStore } from '../features/views/viewStore';
import { notify } from '../lib/toast';

interface ReminderItemProps {
  reminder: Reminder;
  today: string;
  /** Whether the reminder can be dragged (off in the Pinned view). */
  draggable: boolean;
}

const LONG_TEXT_CHARS = 180;
const LONG_TEXT_LINES = 3;
const HIGHLIGHT_MS = 1600;

export function ReminderItem({ reminder, today, draggable }: ReminderItemProps) {
  const toggleAcknowledged = useReminderStore((s) => s.toggleAcknowledged);
  const togglePin = useReminderStore((s) => s.togglePin);
  const updateText = useReminderStore((s) => s.updateText);
  const deleteReminder = useReminderStore((s) => s.deleteReminder);
  const restoreReminder = useReminderStore((s) => s.restoreReminder);
  const moveWithinList = useReminderStore((s) => s.moveWithinList);
  const moveToList = useReminderStore((s) => s.moveToList);
  const lists = useListStore((s) => s.lists);
  const pendingFocusId = useViewStore((s) => s.pendingFocusId);
  const clearFocus = useViewStore((s) => s.clearFocus);

  const sortable = useSortable({
    id: reminder.id,
    data: { listId: reminder.listId },
    disabled: !draggable,
  });

  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(reminder.text);
  const [expanded, setExpanded] = useState(false);
  const [highlighted, setHighlighted] = useState(false);
  const rowRef = useRef<HTMLLIElement | null>(null);

  const acknowledged = isAcknowledged(reminder, today);
  const isLong =
    reminder.text.length > LONG_TEXT_CHARS || reminder.text.split('\n').length > LONG_TEXT_LINES;

  useEffect(() => {
    if (pendingFocusId !== reminder.id) return;
    clearFocus();
    setHighlighted(true);
    rowRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    rowRef.current?.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true });
  }, [pendingFocusId, reminder.id, clearFocus]);

  useEffect(() => {
    if (!highlighted) return;
    const timer = window.setTimeout(() => setHighlighted(false), HIGHLIGHT_MS);
    return () => window.clearTimeout(timer);
  }, [highlighted]);

  const startEdit = () => {
    setDraft(reminder.text);
    setEditing(true);
  };

  const saveEdit = () => {
    updateText(reminder.id, draft);
    setEditing(false);
  };

  const handlePin = () => {
    if (!togglePin(reminder.id)) {
      notify('Pinned set is full. Unpin one to add another.');
    }
  };

  const handleDelete = () => {
    // Move focus to the next reminder in this column, or to its quick-entry field, before removing this row.
    const row = rowRef.current;
    const neighbour =
      row?.nextElementSibling?.querySelector<HTMLInputElement>('input[type="checkbox"]') ??
      row?.previousElementSibling?.querySelector<HTMLInputElement>('input[type="checkbox"]') ??
      row?.closest('section')?.querySelector<HTMLTextAreaElement>('[data-quick-entry]');
    neighbour?.focus();

    const removed = deleteReminder(reminder.id);
    if (removed) {
      notify('Reminder deleted.', { label: 'Undo', onAction: () => restoreReminder(removed) });
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLLIElement>) => {
    if (editing) return;

    if (event.altKey) {
      if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        event.preventDefault();
        const direction: -1 | 1 = event.key === 'ArrowUp' ? -1 : 1;
        moveWithinList(reminder.id, direction);
      } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        const index = lists.findIndex((l) => l.id === reminder.listId);
        const target = lists[index + (event.key === 'ArrowLeft' ? -1 : 1)];
        if (target) moveToList(reminder.id, target.id);
      }
      return;
    }

    // Single-key shortcuts only apply when the checkbox itself has focus.
    if (!(event.target instanceof HTMLInputElement) || event.ctrlKey || event.metaKey) return;
    switch (event.key.toLowerCase()) {
      case 'p':
        event.preventDefault();
        handlePin();
        break;
      case 'e':
        event.preventDefault();
        startEdit();
        break;
      case 'delete':
        event.preventDefault();
        handleDelete();
        break;
    }
  };

  const style = {
    transform: CSS.Translate.toString(sortable.transform),
    transition: sortable.transition,
    opacity: sortable.isDragging ? 0.5 : undefined,
  };

  return (
    <li
      ref={(node) => {
        rowRef.current = node;
        sortable.setNodeRef(node);
      }}
      style={style}
      className="reminder"
      data-acknowledged={acknowledged}
      data-pinned={reminder.pinned}
      data-highlighted={highlighted}
      onKeyDown={onKeyDown}
    >
      {editing ? (
        <div className="reminder__edit">
          <textarea
            className="textarea"
            aria-label="Edit reminder"
            value={draft}
            rows={3}
            maxLength={MAX_REMINDER_LENGTH}
            autoFocus
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                saveEdit();
              } else if (e.key === 'Escape') {
                setEditing(false);
              }
            }}
          />
          <div className="reminder__edit-actions">
            <button className="btn btn--ghost" onClick={() => setEditing(false)}>
              Cancel
            </button>
            <button className="btn btn--primary" onClick={saveEdit}>
              Save
            </button>
          </div>
        </div>
      ) : (
        <>
          {draggable && (
            <button
              ref={sortable.setActivatorNodeRef}
              className="icon-btn icon-btn--sm reminder__handle"
              aria-label="Drag to reorder. Space to pick up, arrow keys to move, Space to drop."
              {...sortable.attributes}
              {...sortable.listeners}
            >
              <GripVertical size={15} aria-hidden="true" />
            </button>
          )}

          <label className="reminder__check">
            <input
              type="checkbox"
              className="reminder__checkbox"
              checked={acknowledged}
              onChange={() => toggleAcknowledged(reminder.id)}
            />
            <span className={`reminder__text${isLong && !expanded ? ' is-clamped' : ''}`}>
              {reminder.text}
            </span>
          </label>

          <div className="reminder__actions">
            {isLong && (
              <button className="text-btn" aria-expanded={expanded} onClick={() => setExpanded((e) => !e)}>
                {expanded ? 'less' : 'more'}
              </button>
            )}
            <button
              className="icon-btn icon-btn--sm"
              aria-pressed={reminder.pinned}
              aria-label={reminder.pinned ? 'Unpin reminder' : 'Pin reminder'}
              onClick={handlePin}
            >
              <Star size={15} aria-hidden="true" fill={reminder.pinned ? 'currentColor' : 'none'} />
            </button>
            <button className="icon-btn icon-btn--sm" aria-label="Edit reminder" onClick={startEdit}>
              <Pencil size={15} aria-hidden="true" />
            </button>
            <button className="icon-btn icon-btn--sm" aria-label="Delete reminder" onClick={handleDelete}>
              <Trash2 size={15} aria-hidden="true" />
            </button>
          </div>
        </>
      )}
    </li>
  );
}
