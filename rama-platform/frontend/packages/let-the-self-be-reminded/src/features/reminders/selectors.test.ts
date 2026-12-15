import { describe, expect, it } from 'vitest';
import { makeReminder, sampleLists } from '../../test/fixtures';
import {
  canPin,
  countsByList,
  isAcknowledged,
  searchReminders,
  visibleColumns,
} from './selectors';
import { MAX_PINNED } from './types';

const TODAY = '2026-03-10';

describe('isAcknowledged', () => {
  it('is false when never acknowledged', () => {
    expect(isAcknowledged(makeReminder(), TODAY)).toBe(false);
  });

  it('is true for an unpinned reminder acknowledged today', () => {
    expect(isAcknowledged(makeReminder({ acknowledgedOn: TODAY }), TODAY)).toBe(true);
  });

  it('resets an unpinned reminder on the next day', () => {
    expect(isAcknowledged(makeReminder({ acknowledgedOn: '2026-03-09' }), TODAY)).toBe(false);
  });

  it('keeps a pinned anchor acknowledged across days', () => {
    const pinned = makeReminder({ pinned: true, acknowledgedOn: '2026-03-01' });
    expect(isAcknowledged(pinned, TODAY)).toBe(true);
  });
});

describe('visibleColumns', () => {
  const all = [
    makeReminder({ id: 'a', listId: 'list-1', text: 'Alpha', pinned: true, position: 0 }),
    makeReminder({ id: 'b', listId: 'list-1', text: 'Beta', position: 1 }),
    makeReminder({ id: 'c', listId: 'list-2', text: 'Gamma', position: 0 }),
  ];

  it('shows every list in the all view', () => {
    expect(visibleColumns({ type: 'all' }, sampleLists, all)).toHaveLength(2);
  });

  it('shows only pinned reminders, and drops lists with none', () => {
    const columns = visibleColumns({ type: 'pinned' }, sampleLists, all);
    expect(columns).toHaveLength(1);
    expect(columns[0].reminders.map((r) => r.id)).toEqual(['a']);
  });

  it('shows a single list in list view', () => {
    const columns = visibleColumns({ type: 'list', listId: 'list-2' }, sampleLists, all);
    expect(columns.map((c) => c.list.id)).toEqual(['list-2']);
  });

  it('places pinned reminders before unpinned ones', () => {
    const mixed = [
      makeReminder({ id: 'x', text: 'Unpinned first by position', position: 0 }),
      makeReminder({ id: 'y', text: 'Pinned later by position', pinned: true, position: 5 }),
    ];
    const [column] = visibleColumns({ type: 'all' }, sampleLists, mixed);
    expect(column.reminders.map((r) => r.id)).toEqual(['y', 'x']);
  });
});

describe('searchReminders', () => {
  const all = [
    makeReminder({ id: 'a', text: 'Stillness behind thought', listId: 'list-1' }),
    makeReminder({ id: 'b', text: 'Morning grounding', listId: 'list-2' }),
  ];

  it('matches case-insensitively and includes the list name', () => {
    const results = searchReminders(all, sampleLists, 'STILL');
    expect(results).toHaveLength(1);
    expect(results[0].listName).toBe('Non-Duality & Inquiry');
  });

  it('returns nothing for a blank query', () => {
    expect(searchReminders(all, sampleLists, '   ')).toEqual([]);
  });
});

describe('pinned limit and counts', () => {
  it('blocks pinning once the limit is reached', () => {
    const full = Array.from({ length: MAX_PINNED }, (_, i) =>
      makeReminder({ id: `p-${i}`, pinned: true }),
    );
    expect(canPin(full)).toBe(false);
    expect(canPin(full.slice(1))).toBe(true);
  });

  it('counts total and open reminders per list', () => {
    const all = [
      makeReminder({ id: 'a', listId: 'list-1', acknowledgedOn: TODAY }),
      makeReminder({ id: 'b', listId: 'list-1' }),
    ];
    expect(countsByList(all, TODAY)['list-1']).toEqual({ total: 2, open: 1 });
  });
});
