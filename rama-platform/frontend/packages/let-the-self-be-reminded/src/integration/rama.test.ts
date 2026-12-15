import { describe, expect, it, vi } from 'vitest';
import { localOnlyBackend } from './backend';
import { createRamaSnapshotBackend, mergeSnapshots, REMINDER_APP_ID, type RamaArtifactClient } from './rama';
import { SNAPSHOT_VERSION, type Snapshot } from '../lib/db';
import { readIntegrationConfig } from './config';

const snapshot: Snapshot = {
  version: SNAPSHOT_VERSION,
  lists: [{ id: 'l1', name: 'Personal', position: 0, createdAt: '2026-01-01T00:00:00.000Z', updatedAt: '2026-01-01T00:00:00.000Z' }],
  reminders: [{ id: 'r1', listId: 'l1', text: 'private reminder', pinned: false, acknowledgedOn: null, position: 0, createdAt: '2026-01-01T00:00:00.000Z', updatedAt: '2026-01-01T00:00:00.000Z' }],
  sync: { deletedLists: {}, deletedReminders: {} },
};

describe('Rama reminder integration', () => {
  it('validates the host adapter mode and defaults to local-only mode', () => {
    expect(readIntegrationConfig(undefined)).toEqual({ mode: 'mock' });
    expect(readIntegrationConfig('rama')).toEqual({ mode: 'rama' });
    expect(() => readIntegrationConfig('staging')).toThrow('Unsupported VITE_API_ADAPTER');
  });

  it('keeps the no-op adapter local and unchanged', async () => {
    expect(localOnlyBackend.enabled).toBe(false);
    await expect(localOnlyBackend.synchronize(snapshot)).resolves.toBe(snapshot);
  });

  it('maps snapshots to the existing per-user artifact contract without putting reminder text in the preview', async () => {
    const saved: unknown[] = [];
    const client: RamaArtifactClient = {
      list: vi.fn(async () => []),
      save: vi.fn(async (artifact) => { saved.push(artifact); }),
    };
    const backend = createRamaSnapshotBackend(client, 'user/123');
    const result = await backend.synchronize(snapshot);
    const artifact = saved[0] as { id: string; content: string; spec?: Record<string, unknown> };
    expect(result).toEqual(snapshot);
    expect(client.list).toHaveBeenCalledWith(REMINDER_APP_ID);
    expect(artifact.id).toContain(encodeURIComponent('user/123'));
    expect(artifact.content).not.toContain('private reminder');
    expect((artifact.spec?.ramaAppData as { ownerUserId: string }).ownerUserId).toBe('user/123');
  });

  it('loads the current user snapshot and merges its newer reminder version', async () => {
    const itemId = `user-${encodeURIComponent('user-1')}`;
    const remote: Snapshot = {
      ...snapshot,
      reminders: [{ ...snapshot.reminders[0], text: 'remote update', updatedAt: '2026-01-03T00:00:00.000Z' }],
    };
    const client: RamaArtifactClient = {
      list: vi.fn(async () => [{
        id: `rama-app-${REMINDER_APP_ID}-${itemId}`,
        title: 'Let The Self Be Reminded',
        content: 'Private reminders · 1 lists · 1 reminders',
        updatedAt: '2026-01-03T00:00:00.000Z',
        spec: {
          ramaAppId: REMINDER_APP_ID,
          ramaItemId: itemId,
          ramaAppData: { schemaVersion: 1, ownerUserId: 'user-1', snapshot: remote, storedAt: '2026-01-03T00:00:00.000Z' },
        },
      }]),
      save: vi.fn(async () => undefined),
    };
    const merged = await createRamaSnapshotBackend(client, 'user-1').synchronize(snapshot);
    expect(merged.reminders[0].text).toBe('remote update');
    expect(client.save).toHaveBeenCalledTimes(1);
  });

  it('merges per-item last-write-wins updates and applies deletion tombstones', () => {
    const newer: Snapshot = { ...snapshot,
      reminders: [{ ...snapshot.reminders[0], text: 'newer', updatedAt: '2026-01-03T00:00:00.000Z' }],
      sync: { deletedLists: {}, deletedReminders: { r1: '2026-01-04T00:00:00.000Z' } },
    };
    const merged = mergeSnapshots(snapshot, newer);
    expect(merged.reminders).toEqual([]);
    expect(merged.sync?.deletedReminders.r1).toBe('2026-01-04T00:00:00.000Z');
  });

  it('leaves its input available for a later retry after a failed remote write', async () => {
    const client: RamaArtifactClient = { list: vi.fn(async () => []), save: vi.fn().mockRejectedValue(new Error('offline')) };
    const backend = createRamaSnapshotBackend(client, 'user-1');
    await expect(backend.synchronize(snapshot)).rejects.toThrow('offline');
    expect(snapshot.reminders[0].text).toBe('private reminder');
    vi.mocked(client.save).mockResolvedValueOnce();
    await expect(backend.synchronize(snapshot)).resolves.toEqual(snapshot);
  });
});
