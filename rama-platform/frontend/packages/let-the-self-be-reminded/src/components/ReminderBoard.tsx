import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  closestCenter,
  DndContext,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core';
import { sortableKeyboardCoordinates } from '@dnd-kit/sortable';
import { useAppStatus } from '../app/status';
import { useListStore } from '../features/lists/listStore';
import { useReminderStore } from '../features/reminders/reminderStore';
import { pinnedCount, remindersInList, visibleColumns } from '../features/reminders/selectors';
import { useViewStore } from '../features/views/viewStore';
import { todayLocalISO } from '../lib/dates';
import { EmptyState } from './EmptyState';
import { ListColumn } from './ListColumn';

interface ReminderBoardProps {
  onCreateList: () => void;
}

const TRACK_PADDING = 16;

export function ReminderBoard({ onCreateList }: ReminderBoardProps) {
  const { hydrated } = useAppStatus();
  const view = useViewStore((s) => s.view);
  const setView = useViewStore((s) => s.setView);
  const lists = useListStore((s) => s.lists);
  const reminders = useReminderStore((s) => s.reminders);
  const placeReminder = useReminderStore((s) => s.placeReminder);

  const trackRef = useRef<HTMLDivElement>(null);
  const [showHint, setShowHint] = useState(false);
  const [activeColumn, setActiveColumn] = useState<string | null>(null);

  const today = todayLocalISO();
  const all = useMemo(() => Object.values(reminders), [reminders]);
  const columns = useMemo(() => visibleColumns(view, lists, all), [view, lists, all]);

  // Show a "scroll" hint when columns overflow, and track which column is nearest the start.
  const updateScrollState = useCallback(() => {
    const track = trackRef.current;
    if (!track) return;
    const overflowing = track.scrollWidth > track.clientWidth + 1;
    const remaining = track.scrollWidth - track.clientWidth - track.scrollLeft;
    setShowHint(overflowing && remaining > 8);

    const origin = track.getBoundingClientRect().left + TRACK_PADDING;
    let nearest: string | null = null;
    let best = Number.POSITIVE_INFINITY;
    track.querySelectorAll<HTMLElement>('[data-list-id]').forEach((column) => {
      const distance = Math.abs(column.getBoundingClientRect().left - origin);
      if (distance < best) {
        best = distance;
        nearest = column.dataset.listId ?? null;
      }
    });
    setActiveColumn(nearest);
  }, []);

  useEffect(() => {
    updateScrollState();
    window.addEventListener('resize', updateScrollState);
    return () => window.removeEventListener('resize', updateScrollState);
  }, [updateScrollState, columns.length]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || view.type === 'pinned') return;
    const targetListId = (over.data.current as { listId?: string } | undefined)?.listId;
    if (!targetListId) return;

    const ordered = remindersInList(Object.values(useReminderStore.getState().reminders), targetListId);
    const overIndex = ordered.findIndex((r) => r.id === over.id);
    placeReminder(String(active.id), targetListId, overIndex < 0 ? ordered.length : overIndex);
  };

  if (!hydrated) {
    return (
      <main id="board" className="board" aria-busy="true" aria-label="Loading reminders">
        <div className="board__track">
          {[0, 1, 2].map((i) => (
            <div key={i} className="column column--skeleton" aria-hidden="true" />
          ))}
        </div>
      </main>
    );
  }

  let content: ReactNode;

  if (lists.length === 0) {
    content = (
      <EmptyState
        title="Nothing held yet"
        message="Create a list to begin gathering the reminders you want to return to."
        actionLabel="Create your first list"
        onAction={onCreateList}
      />
    );
  } else if (view.type === 'pinned' && pinnedCount(all) === 0) {
    content = <EmptyState title="No anchors yet" message="Star a reminder to return to it here." />;
  } else if (columns.length === 0) {
    content = (
      <EmptyState
        title="This list is no longer here"
        actionLabel="Show all reminders"
        onAction={() => setView({ type: 'all' })}
      />
    );
  } else {
    const allowAdd = view.type !== 'pinned';
    const dragEnabled = view.type !== 'pinned';
    content = (
      <>
        <nav className="board-switcher" aria-label="Jump to list">
          {columns.map((column) => (
            <button
              key={column.list.id}
              className="pill"
              aria-current={activeColumn === column.list.id ? 'true' : undefined}
              onClick={() => {
                setActiveColumn(column.list.id);
                document
                  .getElementById(`column-${column.list.id}`)
                  ?.scrollIntoView({ behavior: 'smooth', inline: 'start', block: 'nearest' });
              }}
            >
              {column.list.name}
              <span className="pill__count">{column.reminders.length}</span>
            </button>
          ))}
        </nav>
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
          <div className="board__track" ref={trackRef} onScroll={updateScrollState}>
            {columns.map((column) => (
              <ListColumn
                key={column.list.id}
                list={column.list}
                reminders={column.reminders}
                today={today}
                allowAdd={allowAdd}
                dragEnabled={dragEnabled}
              />
            ))}
          </div>
        </DndContext>
        {showHint && (
          <p className="board__hint" aria-hidden="true">
            ↔ scroll
          </p>
        )}
      </>
    );
  }

  return (
    <main id="board" className="board" aria-label="Reminder board">
      {content}
    </main>
  );
}
