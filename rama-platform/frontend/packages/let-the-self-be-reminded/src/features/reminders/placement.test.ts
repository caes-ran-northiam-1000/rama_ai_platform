import { beforeEach, describe, expect, it } from 'vitest';
import { useReminderStore } from './reminderStore';
import { MAX_PINNED } from './types';
import { remindersInList } from './selectors';

const store = () => useReminderStore.getState();
const orderOf = (listId: string) =>
  remindersInList(Object.values(store().reminders), listId).map((r) => r.text);

beforeEach(() => store().hydrate([]));

describe('placeReminder', () => {
  it('moves a reminder to an index within its own list', () => {
    const a = store().addReminder('list-1', 'A') as string;
    store().addReminder('list-1', 'B');
    store().addReminder('list-1', 'C');
    store().placeReminder(a, 'list-1', 2);
    expect(orderOf('list-1')).toEqual(['B', 'C', 'A']);
  });

  it('moves a reminder into another list at the given index', () => {
    store().addReminder('list-1', 'A');
    const x = store().addReminder('list-2', 'X') as string;
    store().addReminder('list-2', 'Y');
    store().placeReminder(x, 'list-2', 0);
    expect(store().reminders[x].listId).toBe('list-2');
    expect(orderOf('list-2')).toEqual(['X', 'Y']);
    store().placeReminder(x, 'list-1', 5);
    expect(orderOf('list-1')).toEqual(['A', 'X']);
    expect(orderOf('list-2')).toEqual(['Y']);
  });

  it('keeps pinned reminders ahead of unpinned ones', () => {
    const p = store().addReminder('list-1', 'Pinned') as string;
    const u = store().addReminder('list-1', 'Ordinary') as string;
    store().togglePin(p);
    store().placeReminder(u, 'list-1', 0);
    expect(orderOf('list-1')).toEqual(['Pinned', 'Ordinary']);
  });

  it('clamps a pinned reminder into the pinned group', () => {
    const p = store().addReminder('list-1', 'Pinned') as string;
    store().addReminder('list-1', 'Ordinary');
    store().togglePin(p);
    store().placeReminder(p, 'list-1', 1);
    expect(orderOf('list-1')).toEqual(['Pinned', 'Ordinary']);
  });
});

describe('pinAll', () => {
  it('pins every unpinned reminder in a list', () => {
    store().addReminder('list-1', 'A');
    store().addReminder('list-1', 'B');
    expect(store().pinAll('list-1')).toBe(2);
    expect(Object.values(store().reminders).every((r) => r.pinned)).toBe(true);
  });

  it('respects the pinned limit', () => {
    for (let i = 0; i < MAX_PINNED + 3; i += 1) store().addReminder('list-1', `R${i}`);
    expect(store().pinAll('list-1')).toBe(MAX_PINNED);
    expect(store().pinAll('list-1')).toBe(0);
  });
});
