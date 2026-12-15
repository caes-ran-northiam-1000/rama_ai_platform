import { todayLocalISO } from '../../lib/dates';
import { sortLists } from '../lists/selectors';
import type { List } from '../lists/types';
import type { View } from '../views/types';
import { MAX_PINNED, type ListId, type Reminder } from './types';

export interface BoardColumn {
  list: List;
  reminders: Reminder[];
}

export interface ListCount {
  total: number;
  open: number;
}

export interface SearchResult {
  reminder: Reminder;
  listName: string;
}

/**
 * A reminder is acknowledged for today if it was acknowledged today.
 * Pinned anchors stay acknowledged until the user clears them.
 */
export function isAcknowledged(reminder: Reminder, today: string = todayLocalISO()): boolean {
  if (reminder.acknowledgedOn === null) return false;
  return reminder.pinned || reminder.acknowledgedOn === today;
}

/** Pinned first, then by position. */
export function compareReminders(a: Reminder, b: Reminder): number {
  if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
  return a.position - b.position || a.createdAt.localeCompare(b.createdAt);
}

export function remindersInList(all: readonly Reminder[], listId: ListId): Reminder[] {
  return all.filter((r) => r.listId === listId).sort(compareReminders);
}

export function pinnedCount(all: readonly Reminder[]): number {
  return all.reduce((count, r) => (r.pinned ? count + 1 : count), 0);
}

export function canPin(all: readonly Reminder[]): boolean {
  return pinnedCount(all) < MAX_PINNED;
}

export function countsByList(
  all: readonly Reminder[],
  today: string = todayLocalISO(),
): Record<ListId, ListCount> {
  const counts: Record<ListId, ListCount> = {};
  for (const reminder of all) {
    const current = counts[reminder.listId] ?? { total: 0, open: 0 };
    current.total += 1;
    if (!isAcknowledged(reminder, today)) current.open += 1;
    counts[reminder.listId] = current;
  }
  return counts;
}

/** The columns the board shows for a view. Lists are always in sidebar order. */
export function visibleColumns(
  view: View,
  lists: readonly List[],
  all: readonly Reminder[],
): BoardColumn[] {
  const ordered = sortLists(lists);
  switch (view.type) {
    case 'all':
      return ordered.map((list) => ({ list, reminders: remindersInList(all, list.id) }));
    case 'pinned':
      return ordered
        .map((list) => ({
          list,
          reminders: remindersInList(all, list.id).filter((r) => r.pinned),
        }))
        .filter((column) => column.reminders.length > 0);
    case 'list':
      return ordered
        .filter((list) => list.id === view.listId)
        .map((list) => ({ list, reminders: remindersInList(all, list.id) }));
  }
}

/** Case-insensitive substring search over reminder text, newest first. */
export function searchReminders(
  all: readonly Reminder[],
  lists: readonly List[],
  query: string,
  limit = 30,
): SearchResult[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [];
  const names = new Map<string, string>(lists.map((list): [string, string] => [list.id, list.name]));
  return all
    .filter((r) => r.text.toLowerCase().includes(needle))
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
    .slice(0, limit)
    .map((reminder) => ({
      reminder,
      listName: names.get(reminder.listId) ?? 'Unknown list',
    }));
}
