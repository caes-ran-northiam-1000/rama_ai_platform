import { beforeEach, describe, expect, it } from 'vitest';
import { useListStore } from './listStore';
import { isListNameTaken, uniqueListName } from './selectors';

const store = () => useListStore.getState();

beforeEach(() => store().hydrate([]));

describe('duplicate list names', () => {
  it('refuses a name that already exists, ignoring case', () => {
    store().addList('Daily Orientation');
    expect(store().addList('daily   orientation')).toBeNull();
    expect(store().lists).toHaveLength(1);
  });

  it('allows a list to keep its own name when renamed', () => {
    const id = store().addList('Evening') as string;
    expect(store().renameList(id, 'evening')).toBe(true);
  });

  it('refuses to rename into another list name', () => {
    store().addList('A');
    const b = store().addList('B') as string;
    expect(store().renameList(b, 'a')).toBe(false);
    expect(store().lists[1].name).toBe('B');
  });

  it('suggests a unique name for imports', () => {
    store().addList('Notes');
    expect(uniqueListName(store().lists, 'Notes')).toBe('Notes (2)');
    expect(isListNameTaken(store().lists, 'Notes')).toBe(true);
  });
});

describe('list colours', () => {
  it('sets and clears a colour', () => {
    const id = store().addList('Colour me') as string;
    store().setListColor(id, 'sage');
    expect(store().lists[0].color).toBe('sage');
    store().setListColor(id, undefined);
    expect(store().lists[0].color).toBeUndefined();
  });
});
