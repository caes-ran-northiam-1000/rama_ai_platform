import { act, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Providers } from './providers';
import type { SnapshotBackend } from '../integration/backend';
import { SNAPSHOT_VERSION, type Snapshot } from '../lib/db';

afterEach(() => vi.useRealTimers());

describe('sync retry behavior', () => {
  it('keeps local-first operation and retries a failed Rama sync', async () => {
    vi.useFakeTimers();
    const empty: Snapshot = { version: SNAPSHOT_VERSION, lists: [], reminders: [], sync: { deletedLists: {}, deletedReminders: {} } };
    const synchronize = vi.fn<SnapshotBackend['synchronize']>()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue(empty);
    const backend: SnapshotBackend = { enabled: true, synchronize };

    await act(async () => {
      render(<Providers backend={backend}><div>Reminder workspace</div></Providers>);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(synchronize).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(synchronize).toHaveBeenCalledTimes(2);
  });
});
