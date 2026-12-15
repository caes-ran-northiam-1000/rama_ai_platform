import { beforeEach, describe, expect, it } from 'vitest';
import { useListStore } from './listStore';

const store = () => useListStore.getState();

beforeEach(() => {
  store().hydrate([]);
});

describe('listStore', () => {
  it('adds lists in order and normalises names', () => {
    store().addList('  Daily   Orientation ');
    store().addList('Evening');
    expect(store().lists.map((l) => l.name)).toEqual(['Daily Orientation', 'Evening']);
    expect(store().lists.map((l) => l.position)).toEqual([0, 1]);
  });

  it('refuses blank names', () => {
    expect(store().addList('   ')).toBeNull();
    store().renameList(store().lists[0]?.id ?? 'none', '   ');
    expect(store().lists).toHaveLength(0);
  });

  it('moves lists and keeps positions in step', () => {
    const a = store().addList('A') as string;
    store().addList('B');
    store().moveList(a, 1);
    expect(store().lists.map((l) => l.name)).toEqual(['B', 'A']);
    expect(store().lists.map((l) => l.position)).toEqual([0, 1]);
  });

  it('deletes a list and renumbers the rest', () => {
    const a = store().addList('A') as string;
    store().addList('B');
    store().deleteList(a);
    expect(store().lists.map((l) => [l.name, l.position])).toEqual([['B', 0]]);
  });
});
