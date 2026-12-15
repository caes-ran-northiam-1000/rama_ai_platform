import { beforeEach, describe, expect, it } from 'vitest';
import { MAX_REMINDER_LENGTH, useReminderStore } from './reminderStore';
import { MAX_PINNED } from './types';

const store = () => useReminderStore.getState();
const TODAY = '2026-03-10';

beforeEach(() => {
  store().hydrate([]);
});

describe('addReminder', () => {
  it('trims text and assigns the next position in the list', () => {
    const a = store().addReminder('list-1', '  Look into the root of "I"  ');
    const b = store().addReminder('list-1', 'Second');
    expect(a).not.toBeNull();
    expect(b).not.toBeNull();
    expect(store().reminders[a as string].text).toBe('Look into the root of "I"');
    expect(store().reminders[b as string].position).toBe(1);
  });

  it('ignores blank text', () => {
    expect(store().addReminder('list-1', '   ')).toBeNull();
    expect(Object.keys(store().reminders)).toHaveLength(0);
  });

  it('caps overly long text', () => {
    const id = store().addReminder('list-1', 'x'.repeat(MAX_REMINDER_LENGTH + 50)) as string;
    expect(store().reminders[id].text).toHaveLength(MAX_REMINDER_LENGTH);
  });
});

describe('toggleAcknowledged', () => {
  it('acknowledges for the given day and clears on a second toggle', () => {
    const id = store().addReminder('list-1', 'Witness') as string;
    store().toggleAcknowledged(id, TODAY);
    expect(store().reminders[id].acknowledgedOn).toBe(TODAY);
    store().toggleAcknowledged(id, TODAY);
    expect(store().reminders[id].acknowledgedOn).toBeNull();
  });
});

describe('togglePin', () => {
  it('stops pinning at the limit', () => {
    const ids: string[] = [];
    for (let i = 0; i < MAX_PINNED + 1; i += 1) {
      ids.push(store().addReminder('list-1', `Anchor ${i}`) as string);
    }
    ids.slice(0, MAX_PINNED).forEach((id) => expect(store().togglePin(id)).toBe(true));
    expect(store().togglePin(ids[MAX_PINNED])).toBe(false);
    expect(store().reminders[ids[MAX_PINNED]].pinned).toBe(false);
  });
});

describe('moveWithinList', () => {
  it('swaps with the neighbour but not across the pinned boundary', () => {
    const first = store().addReminder('list-1', 'First') as string;
    const second = store().addReminder('list-1', 'Second') as string;
    store().moveWithinList(second, -1);
    expect(store().reminders[second].position).toBe(0);
    expect(store().reminders[first].position).toBe(1);

    store().togglePin(first);
    store().moveWithinList(second, 1);
    expect(store().reminders[second].position).toBe(0);
  });
});

describe('deleteReminder and restoreReminder', () => {
  it('restores a deleted reminder with its text intact', () => {
    const id = store().addReminder('list-1', 'Keep this') as string;
    const removed = store().deleteReminder(id);
    expect(store().reminders[id]).toBeUndefined();
    expect(removed).toBeDefined();
    if (removed) store().restoreReminder(removed);
    expect(store().reminders[id].text).toBe('Keep this');
  });
});

describe('clearAcknowledged and deleteForList', () => {
  it('clears only acknowledgments in the given list', () => {
    const a = store().addReminder('list-1', 'A') as string;
    const b = store().addReminder('list-2', 'B') as string;
    store().toggleAcknowledged(a, TODAY);
    store().toggleAcknowledged(b, TODAY);
    expect(store().clearAcknowledged('list-1', TODAY)).toBe(1);
    expect(store().reminders[a].acknowledgedOn).toBeNull();
    expect(store().reminders[b].acknowledgedOn).toBe(TODAY);
  });

  it('removes every reminder in a deleted list', () => {
    store().addReminder('list-1', 'A');
    store().addReminder('list-1', 'B');
    store().addReminder('list-2', 'C');
    expect(store().deleteForList('list-1')).toBe(2);
    expect(Object.values(store().reminders).map((r) => r.listId)).toEqual(['list-2']);
  });
});
