import { useCallback, useRef, useState } from 'react';
import { useDroppable } from '@dnd-kit/core';
import { SortableContext, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { MoreVertical } from 'lucide-react';
import { deleteListWithReminders, exportListMarkdown } from '../features/lists/actions';
import { useListStore } from '../features/lists/listStore';
import { isListNameTaken } from '../features/lists/selectors';
import { LIST_COLORS, MAX_LIST_NAME, normalizeListName, type List } from '../features/lists/types';
import { useReminderStore } from '../features/reminders/reminderStore';
import { isAcknowledged } from '../features/reminders/selectors';
import type { Reminder } from '../features/reminders/types';
import { notify } from '../lib/toast';
import { useOutsideClick } from '../lib/useOutsideClick';
import { ConfirmDialog } from './ConfirmDialog';
import { QuickEntry } from './QuickEntry';
import { ReminderItem } from './ReminderItem';

interface ListColumnProps {
  list: List;
  reminders: Reminder[];
  today: string;
  allowAdd: boolean;
  dragEnabled: boolean;
}

export function ListColumn({ list, reminders, today, allowAdd, dragEnabled }: ListColumnProps) {
  const lists = useListStore((s) => s.lists);
  const renameList = useListStore((s) => s.renameList);
  const setListColor = useListStore((s) => s.setListColor);
  const clearAcknowledged = useReminderStore((s) => s.clearAcknowledged);
  const pinAll = useReminderStore((s) => s.pinAll);

  const [menuOpen, setMenuOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  useOutsideClick(menuRef, closeMenu, menuOpen);

  const drop = useDroppable({
    id: `column:${list.id}`,
    data: { listId: list.id },
    disabled: !dragEnabled,
  });

  const titleId = `column-title-${list.id}`;
  const openCount = reminders.filter((r) => !isAcknowledged(r, today)).length;

  const finishRename = (name: string | null) => {
    if (name !== null) {
      const clean = normalizeListName(name);
      if (clean && isListNameTaken(lists, clean, list.id)) {
        notify('Another list already has that name.');
      } else {
        renameList(list.id, name);
      }
    }
    setRenaming(false);
  };

  const cycleColor = () => {
    const order: (List['color'] | undefined)[] = [undefined, ...LIST_COLORS];
    const next = order[(order.indexOf(list.color) + 1) % order.length];
    setListColor(list.id, next);
    notify(next ? `Column colour: ${next}.` : 'Column colour cleared.');
  };

  return (
    <section
      ref={drop.setNodeRef}
      id={`column-${list.id}`}
      className="column"
      aria-labelledby={titleId}
      data-list-id={list.id}
      data-color={list.color ?? 'none'}
      data-over={drop.isOver}
    >
      <header className="column__header">
        {renaming ? (
          <RenameField initial={list.name} onDone={finishRename} />
        ) : (
          <h2 id={titleId} className="column__title">
            {list.name}
          </h2>
        )}
        <span className="column__count" aria-label={`${openCount} open of ${reminders.length}`}>
          {openCount}/{reminders.length}
        </span>

        <div className="menu-anchor" ref={menuRef}>
          <button
            className="icon-btn icon-btn--sm"
            aria-label={`Options for ${list.name}`}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((o) => !o)}
          >
            <MoreVertical size={16} aria-hidden="true" />
          </button>
          {menuOpen && (
            <div className="menu" role="menu">
              <MenuItem
                onSelect={() => {
                  setMenuOpen(false);
                  setRenaming(true);
                }}
              >
                Rename
              </MenuItem>
              <MenuItem
                onSelect={() => {
                  setMenuOpen(false);
                  const changed = clearAcknowledged(list.id, today);
                  notify(changed === 0 ? 'Nothing to clear.' : `Cleared ${changed} acknowledged in “${list.name}”.`);
                }}
              >
                Clear acknowledged
              </MenuItem>
              <MenuItem
                onSelect={() => {
                  setMenuOpen(false);
                  const pinned = pinAll(list.id);
                  notify(
                    pinned === 0
                      ? 'Nothing more to pin. The pinned set may be full.'
                      : `Pinned ${pinned} ${pinned === 1 ? 'reminder' : 'reminders'}.`,
                  );
                }}
              >
                Pin all
              </MenuItem>
              <MenuItem onSelect={cycleColor}>Change colour</MenuItem>
              <MenuItem
                onSelect={() => {
                  setMenuOpen(false);
                  exportListMarkdown(list.id);
                }}
              >
                Export as Markdown
              </MenuItem>
              <MenuItem
                danger
                onSelect={() => {
                  setMenuOpen(false);
                  setConfirmDelete(true);
                }}
              >
                Delete list
              </MenuItem>
            </div>
          )}
        </div>
      </header>

      {allowAdd && <QuickEntry listId={list.id} />}

      <SortableContext items={reminders.map((r) => r.id)} strategy={verticalListSortingStrategy}>
        <ul className="column__list">
          {reminders.length === 0 ? (
            <li className="column__empty">Nothing held here yet.</li>
          ) : (
            reminders.map((reminder) => (
              <ReminderItem
                key={reminder.id}
                reminder={reminder}
                today={today}
                draggable={dragEnabled}
              />
            ))
          )}
        </ul>
      </SortableContext>

      <ConfirmDialog
        open={confirmDelete}
        title={`Delete “${list.name}”?`}
        message={`This deletes the list and its ${reminders.length} ${
          reminders.length === 1 ? 'reminder' : 'reminders'
        }. This cannot be undone.`}
        confirmLabel="Delete list"
        onCancel={() => setConfirmDelete(false)}
        onConfirm={() => {
          setConfirmDelete(false);
          deleteListWithReminders(list.id);
        }}
      />
    </section>
  );
}

function MenuItem({
  children,
  onSelect,
  danger = false,
}: {
  children: React.ReactNode;
  onSelect: () => void;
  danger?: boolean;
}) {
  return (
    <button
      role="menuitem"
      className={`menu__item${danger ? ' menu__item--danger' : ''}`}
      onClick={onSelect}
    >
      {children}
    </button>
  );
}

function RenameField({ initial, onDone }: { initial: string; onDone: (name: string | null) => void }) {
  const [value, setValue] = useState(initial);
  const finished = useRef(false);

  // Enter, Escape and blur can all fire for one edit; only the first one counts.
  const finish = (name: string | null) => {
    if (finished.current) return;
    finished.current = true;
    onDone(name);
  };

  return (
    <input
      className="input input--title"
      aria-label="List name"
      autoFocus
      value={value}
      maxLength={MAX_LIST_NAME}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === 'Enter') finish(value);
        if (e.key === 'Escape') finish(null);
      }}
      onBlur={() => finish(value)}
    />
  );
}
