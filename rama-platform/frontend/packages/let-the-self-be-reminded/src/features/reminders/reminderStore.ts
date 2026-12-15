import { create } from 'zustand';
import { todayLocalISO } from '../../lib/dates';
import { createId } from '../../lib/ids';
import { MAX_PINNED, type ListId, type Reminder, type ReminderId } from './types';
import { canPin, isAcknowledged, pinnedCount, remindersInList } from './selectors';

export const MAX_REMINDER_LENGTH = 2000;

interface ReminderState {
  reminders: Record<ReminderId, Reminder>;
  hydrate: (items: Reminder[]) => void;
  /** Returns the new id, or null when the text is blank. */
  addReminder: (listId: ListId, text: string) => ReminderId | null;
  updateText: (id: ReminderId, text: string) => void;
  /** Returns false when the pinned limit blocks pinning. */
  togglePin: (id: ReminderId) => boolean;
  /** Pins as many unpinned reminders in a list as the limit allows. Returns how many were pinned. */
  pinAll: (listId: ListId) => number;
  toggleAcknowledged: (id: ReminderId, today?: string) => void;
  deleteReminder: (id: ReminderId) => Reminder | undefined;
  restoreReminder: (reminder: Reminder) => void;
  moveWithinList: (id: ReminderId, direction: -1 | 1) => void;
  moveToList: (id: ReminderId, listId: ListId) => void;
  /** Moves a reminder to `index` in a list (drag and drop). Keeps pinned and unpinned groups apart. */
  placeReminder: (id: ReminderId, listId: ListId, index: number) => void;
  /** Returns how many reminders were changed. */
  clearAcknowledged: (listId: ListId, today?: string) => number;
  /** Returns how many reminders were removed. */
  deleteForList: (listId: ListId) => number;
}

function nextPosition(all: Record<ReminderId, Reminder>, listId: ListId): number {
  let max = -1;
  for (const reminder of Object.values(all)) {
    if (reminder.listId === listId && reminder.position > max) max = reminder.position;
  }
  return max + 1;
}

export const useReminderStore = create<ReminderState>()((set, get) => {
  const patch = (id: ReminderId, changes: Partial<Reminder>) => {
    set((state) => {
      const current = state.reminders[id];
      if (!current) return state;
      return {
        reminders: {
          ...state.reminders,
          [id]: { ...current, ...changes, updatedAt: new Date().toISOString() },
        },
      };
    });
  };

  return {
    reminders: {},

    hydrate: (items) => set({ reminders: Object.fromEntries(items.map((r) => [r.id, r])) }),

    addReminder: (listId, text) => {
      const clean = text.trim().slice(0, MAX_REMINDER_LENGTH);
      if (!clean) return null;
      const id = createId();
      const now = new Date().toISOString();
      const reminder: Reminder = {
        id,
        listId,
        text: clean,
        pinned: false,
        acknowledgedOn: null,
        position: nextPosition(get().reminders, listId),
        createdAt: now,
        updatedAt: now,
      };
      set((state) => ({ reminders: { ...state.reminders, [id]: reminder } }));
      return id;
    },

    updateText: (id, text) => {
      const clean = text.trim().slice(0, MAX_REMINDER_LENGTH);
      if (!clean) return;
      patch(id, { text: clean });
    },

    togglePin: (id) => {
      const { reminders } = get();
      const current = reminders[id];
      if (!current) return false;
      if (!current.pinned && !canPin(Object.values(reminders))) return false;
      patch(id, { pinned: !current.pinned });
      return true;
    },

    pinAll: (listId) => {
      const all = Object.values(get().reminders);
      const room = Math.max(0, MAX_PINNED - pinnedCount(all));
      const chosen = remindersInList(all, listId)
        .filter((r) => !r.pinned)
        .slice(0, room);
      if (chosen.length === 0) return 0;
      const now = new Date().toISOString();
      set((state) => {
        const next = { ...state.reminders };
        for (const reminder of chosen) {
          next[reminder.id] = { ...reminder, pinned: true, updatedAt: now };
        }
        return { reminders: next };
      });
      return chosen.length;
    },

    toggleAcknowledged: (id, today = todayLocalISO()) => {
      const current = get().reminders[id];
      if (!current) return;
      const acknowledged = isAcknowledged(current, today);
      patch(id, { acknowledgedOn: acknowledged ? null : today });
    },

    deleteReminder: (id) => {
      const current = get().reminders[id];
      if (!current) return undefined;
      set((state) => {
        const next = { ...state.reminders };
        delete next[id];
        return { reminders: next };
      });
      return current;
    },

    restoreReminder: (reminder) => {
      const now = new Date().toISOString();
      set((state) => ({
        reminders: {
          ...state.reminders,
          [reminder.id]: { ...reminder, updatedAt: now, position: nextPosition(state.reminders, reminder.listId) },
        },
      }));
    },

    moveWithinList: (id, direction) => {
      const { reminders } = get();
      const current = reminders[id];
      if (!current) return;
      const ordered = remindersInList(Object.values(reminders), current.listId);
      const index = ordered.findIndex((r) => r.id === id);
      const neighbour = ordered[index + direction];
      // Keep pinned anchors and ordinary reminders in their own groups.
      if (!neighbour || neighbour.pinned !== current.pinned) return;
      const now = new Date().toISOString();
      set((state) => ({
        reminders: {
          ...state.reminders,
          [current.id]: { ...current, position: neighbour.position, updatedAt: now },
          [neighbour.id]: { ...neighbour, position: current.position, updatedAt: now },
        },
      }));
    },

    moveToList: (id, listId) => {
      const { reminders } = get();
      const current = reminders[id];
      if (!current || current.listId === listId) return;
      patch(id, { listId, position: nextPosition(reminders, listId) });
    },

    placeReminder: (id, listId, index) => {
      const { reminders } = get();
      const current = reminders[id];
      if (!current) return;
      const now = new Date().toISOString();
      const others = remindersInList(Object.values(reminders), listId).filter((r) => r.id !== id);
      const pinnedOthers = others.filter((r) => r.pinned).length;

      let target = Math.max(0, Math.min(index, others.length));
      target = current.pinned ? Math.min(target, pinnedOthers) : Math.max(target, pinnedOthers);

      const moved: Reminder = { ...current, listId, updatedAt: now };
      const ordered = [...others.slice(0, target), moved, ...others.slice(target)];

      set((state) => {
        const next = { ...state.reminders };
        ordered.forEach((reminder, position) => {
            next[reminder.id] = { ...reminder, position, updatedAt: now };
        });
        return { reminders: next };
      });
    },

    clearAcknowledged: (listId, today = todayLocalISO()) => {
      const { reminders } = get();
      const targets = Object.values(reminders).filter(
        (r) => r.listId === listId && isAcknowledged(r, today),
      );
      if (targets.length === 0) return 0;
      const now = new Date().toISOString();
      set((state) => {
        const next = { ...state.reminders };
        for (const reminder of targets) {
          next[reminder.id] = { ...reminder, acknowledgedOn: null, updatedAt: now };
        }
        return { reminders: next };
      });
      return targets.length;
    },

    deleteForList: (listId) => {
      const doomed = Object.values(get().reminders).filter((r) => r.listId === listId);
      if (doomed.length === 0) return 0;
      set((state) => {
        const next = { ...state.reminders };
        for (const reminder of doomed) delete next[reminder.id];
        return { reminders: next };
      });
      return doomed.length;
    },
  };
});
