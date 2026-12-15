import type { Snapshot } from '../lib/db';

export type SyncStatus = 'disabled' | 'idle' | 'syncing' | 'synced' | 'error';

export interface SnapshotBackend {
  readonly enabled: boolean;
  synchronize(snapshot: Snapshot): Promise<Snapshot>;
}

/** Local-only adapter used for mock mode and standalone builds. */
export const localOnlyBackend: SnapshotBackend = {
  enabled: false,
  async synchronize(snapshot) { return snapshot; },
};

