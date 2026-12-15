import type { List } from '../features/lists/types';
import type { Reminder } from '../features/reminders/types';

const EPOCH = '2026-01-01T00:00:00.000Z';

export function makeList(overrides: Partial<List> = {}): List {
  return {
    id: 'list-1',
    name: 'Non-Duality & Inquiry',
    position: 0,
    createdAt: EPOCH,
    ...overrides,
  };
}

export function makeReminder(overrides: Partial<Reminder> = {}): Reminder {
  return {
    id: 'r-1',
    listId: 'list-1',
    text: 'Stillness behind thought',
    pinned: false,
    acknowledgedOn: null,
    position: 0,
    createdAt: EPOCH,
    updatedAt: EPOCH,
    ...overrides,
  };
}

export const sampleLists: List[] = [
  makeList({ id: 'list-1', name: 'Non-Duality & Inquiry', position: 0 }),
  makeList({ id: 'list-2', name: 'Daily Orientation', position: 1 }),
];
