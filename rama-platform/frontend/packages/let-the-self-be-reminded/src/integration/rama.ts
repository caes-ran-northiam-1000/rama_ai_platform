import type { List } from '../features/lists/types';
import type { Reminder } from '../features/reminders/types';
import { SNAPSHOT_VERSION, type Snapshot } from '../lib/db';
import type { SnapshotBackend } from './backend';

export const REMINDER_APP_ID = 'let-the-self-be-reminded';

export interface RamaArtifact {
  id: string;
  title: string;
  content: string;
  spec?: Record<string, unknown>;
  updatedAt: string;
  versions?: { content: string; savedAt: string }[];
  archived?: boolean;
}

export interface RamaArtifactClient {
  list(appId: string): Promise<RamaArtifact[]>;
  save(artifact: RamaArtifact): Promise<void>;
}

interface StoredSnapshot {
  schemaVersion: 1;
  ownerUserId: string;
  snapshot: Snapshot;
  storedAt: string;
}

function timestamp(value?: string): number {
  const parsed = value ? Date.parse(value) : 0;
  return Number.isFinite(parsed) ? parsed : 0;
}

function entityTimestamp(value: { updatedAt?: string; createdAt?: string }): number {
  return timestamp(value.updatedAt ?? value.createdAt);
}

function mergeEntities<T extends { id: string; updatedAt?: string; createdAt?: string }>(
  local: T[], remote: T[], deleted: Record<string, string>,
): T[] {
  const merged = new Map<string, T>();
  for (const item of remote) merged.set(item.id, item);
  for (const item of local) {
    const current = merged.get(item.id);
    if (!current || entityTimestamp(item) >= entityTimestamp(current)) merged.set(item.id, item);
  }
  for (const [id, deletedAt] of Object.entries(deleted)) {
    const current = merged.get(id);
    if (!current || timestamp(deletedAt) >= entityTimestamp(current)) merged.delete(id);
  }
  return [...merged.values()];
}

export function mergeSnapshots(local: Snapshot, remote: Snapshot): Snapshot {
  const localSync = local.sync ?? { deletedLists: {}, deletedReminders: {} };
  const remoteSync = remote.sync ?? { deletedLists: {}, deletedReminders: {} };
  const deletedLists = { ...remoteSync.deletedLists, ...localSync.deletedLists };
  const deletedReminders = { ...remoteSync.deletedReminders, ...localSync.deletedReminders };
  for (const [id, at] of Object.entries(remoteSync.deletedLists)) {
    if (timestamp(at) > timestamp(deletedLists[id])) deletedLists[id] = at;
  }
  for (const [id, at] of Object.entries(remoteSync.deletedReminders)) {
    if (timestamp(at) > timestamp(deletedReminders[id])) deletedReminders[id] = at;
  }
  const lists = mergeEntities<List>(local.lists, remote.lists, deletedLists);
  const activeListIds = new Set(lists.map((list) => list.id));
  const reminders = mergeEntities<Reminder>(local.reminders, remote.reminders, deletedReminders)
    .filter((reminder) => activeListIds.has(reminder.listId));
  return {
    version: SNAPSHOT_VERSION,
    lists: lists.sort((a, b) => a.position - b.position),
    reminders,
    sync: { deletedLists, deletedReminders },
  };
}

function isStoredSnapshot(value: unknown, userId: string): value is StoredSnapshot {
  if (!value || typeof value !== 'object') return false;
  const candidate = value as Partial<StoredSnapshot>;
  return candidate.schemaVersion === 1 && candidate.ownerUserId === userId &&
    Boolean(candidate.snapshot && Array.isArray(candidate.snapshot.lists) &&
      Array.isArray(candidate.snapshot.reminders));
}

export function createRamaSnapshotBackend(client: RamaArtifactClient, userId: string): SnapshotBackend {
  if (!userId.trim()) throw new Error('Rama reminder sync requires an authenticated user.');
  const itemId = `user-${encodeURIComponent(userId)}`;
  const artifactId = `rama-app-${REMINDER_APP_ID}-${itemId}`;

  return {
    enabled: true,
    async synchronize(snapshot) {
      const artifacts = await client.list(REMINDER_APP_ID);
      const artifact = artifacts.find((item) => item.id === artifactId &&
        item.spec?.ramaAppId === REMINDER_APP_ID && item.spec?.ramaItemId === itemId);
      let merged = snapshot;
      if (artifact) {
        const stored: unknown = artifact.spec?.ramaAppData;
        if (!isStoredSnapshot(stored, userId)) {
          throw new Error('Rama reminder data did not match the signed-in account.');
        }
        merged = mergeSnapshots(snapshot, stored.snapshot);
      }

      const now = Date.now();
      const payload: StoredSnapshot = {
        schemaVersion: 1,
        ownerUserId: userId,
        snapshot: merged,
        storedAt: new Date(now).toISOString(),
      };
      const safePreview = `Private reminders · ${merged.lists.length} lists · ${merged.reminders.length} reminders`;
      const savedAt = new Date(now).toISOString();
      await client.save({
        id: artifactId,
        title: 'Let The Self Be Reminded',
        content: safePreview,
        spec: { ramaAppId: REMINDER_APP_ID, ramaItemId: itemId, ramaAppData: payload },
        updatedAt: savedAt,
        versions: [{ content: safePreview, savedAt }],
        archived: false,
      });
      return merged;
    },
  };
}

