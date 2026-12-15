import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useListStore } from '../features/lists/listStore';
import { useReminderStore } from '../features/reminders/reminderStore';
import { readSnapshot, SNAPSHOT_VERSION, writeSnapshot, type Snapshot } from '../lib/db';
import { notify } from '../lib/toast';
import { localOnlyBackend, type SnapshotBackend, type SyncStatus } from '../integration/backend';
import { mergeSnapshots } from '../integration/rama';
import { StatusContext } from './status';

const SAVE_DEBOUNCE_MS = 250;
const SYNC_DEBOUNCE_MS = 450;

function emptySnapshot(): Snapshot {
  return { version: SNAPSHOT_VERSION, lists: [], reminders: [], sync: { deletedLists: {}, deletedReminders: {} } };
}

function currentSnapshot(previous: Snapshot): Snapshot {
  const lists = useListStore.getState().lists;
  const reminders = Object.values(useReminderStore.getState().reminders);
  const now = new Date().toISOString();
  const listIds = new Set(lists.map((item) => item.id));
  const reminderIds = new Set(reminders.map((item) => item.id));
  const sync = previous.sync ?? { deletedLists: {}, deletedReminders: {} };
  const deletedLists = { ...sync.deletedLists };
  const deletedReminders = { ...sync.deletedReminders };
  for (const item of previous.lists) if (!listIds.has(item.id)) deletedLists[item.id] = now;
  for (const item of previous.reminders) if (!reminderIds.has(item.id)) deletedReminders[item.id] = now;
  return { version: SNAPSHOT_VERSION, lists, reminders, sync: { deletedLists, deletedReminders } };
}

export function Providers({
  children,
  backend = localOnlyBackend,
  snapshotKey = 'snapshot',
}: {
  children: ReactNode;
  backend?: SnapshotBackend;
  snapshotKey?: string;
}) {
  const [hydrated, setHydrated] = useState(false);
  const [online, setOnline] = useState(() => typeof navigator === 'undefined' || navigator.onLine);
  const [syncStatus, setSyncStatus] = useState<SyncStatus>(backend.enabled ? 'idle' : 'disabled');
  const [syncError, setSyncError] = useState(false);
  const baseline = useRef<Snapshot>(emptySnapshot());

  useEffect(() => {
    const handleOnline = () => setOnline(true);
    const handleOffline = () => setOnline(false);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  const syncLatest = useCallback(async (snapshot: Snapshot) => {
    if (!backend.enabled || (typeof navigator !== 'undefined' && !navigator.onLine)) return;
    setSyncStatus('syncing');
    try {
      const merged = await backend.synchronize(snapshot);
      baseline.current = mergeSnapshots(merged, snapshot);
      await writeSnapshot(baseline.current, snapshotKey);
      setSyncStatus('synced');
      setSyncError(false);
      return baseline.current;
    } catch {
      setSyncStatus('error');
      setSyncError(true);
      return null;
    }
  }, [backend, snapshotKey]);

  useEffect(() => {
    let cancelled = false;
    let ready = false;
    let loadFailed = false;
    let applying = false;
    let saveTimer: number | undefined;
    let syncTimer: number | undefined;
    let retryTimer: number | undefined;
    let retryDelay = 1500;

    const applySnapshot = (snapshot: Snapshot) => {
      baseline.current = snapshot;
      applying = true;
      useListStore.getState().hydrate(snapshot.lists);
      useReminderStore.getState().hydrate(snapshot.reminders);
      applying = false;
    };

    const scheduleRetry = () => {
      window.clearTimeout(retryTimer);
      retryTimer = window.setTimeout(() => saveAndSync(), retryDelay);
      retryDelay = Math.min(retryDelay * 2, 30000);
    };

    const saveAndSync = () => {
      window.clearTimeout(saveTimer);
      saveTimer = window.setTimeout(() => {
        const snapshot = currentSnapshot(baseline.current);
        baseline.current = snapshot;
        writeSnapshot(snapshot, snapshotKey).then(async () => {
          if (!backend.enabled) return;
          window.clearTimeout(syncTimer);
          syncTimer = window.setTimeout(async () => {
            const synced = await syncLatest(snapshot);
            if (cancelled) return;
            if (synced) {
              retryDelay = 1500;
              applySnapshot(synced);
            } else if (backend.enabled) {
              scheduleRetry();
            }
          }, SYNC_DEBOUNCE_MS);
        }).catch(() => notify('Could not save your latest change. Keep this tab open and try again.'));
      }, SAVE_DEBOUNCE_MS);
    };

    const onChange = () => {
      if (ready && !loadFailed && !applying) saveAndSync();
    };
    const unsubscribeLists = useListStore.subscribe(onChange);
    const unsubscribeReminders = useReminderStore.subscribe(onChange);
    const handleOnline = () => {
      if (backend.enabled && baseline.current) {
        void syncLatest(baseline.current).then((snapshot) => {
          if (snapshot && !cancelled) applySnapshot(snapshot);
          else if (!cancelled) scheduleRetry();
        });
      }
    };
    window.addEventListener('online', handleOnline);

    readSnapshot(snapshotKey).then(async (saved) => {
      if (cancelled) return;
      const local = saved ?? currentSnapshot(emptySnapshot());
      // Accept edits made while the initial IndexedDB read was in flight.
      // Store subscriptions are armed now so changes during the first write are queued.
      ready = true;
      applySnapshot(local);
      void writeSnapshot(local, snapshotKey).catch(() => {
        notify('Could not save your latest change. Keep this tab open and try again.');
      });
      if (cancelled) return;
      setHydrated(true);
      if (backend.enabled) {
        if (typeof navigator !== 'undefined' && !navigator.onLine) {
          setSyncStatus('idle');
          return;
        }
        const merged = await syncLatest(local);
        if (cancelled) return;
        if (merged) applySnapshot(merged);
        else scheduleRetry();
      }
    }).catch(() => {
      loadFailed = true;
      if (!cancelled) {
        notify('Saved reminders could not be loaded. Saving is paused to protect your data.');
        setHydrated(true);
      }
    });

    return () => {
      cancelled = true;
      unsubscribeLists();
      unsubscribeReminders();
      window.removeEventListener('online', handleOnline);
      window.clearTimeout(saveTimer);
      window.clearTimeout(syncTimer);
      window.clearTimeout(retryTimer);
    };
  }, [backend, snapshotKey, syncLatest]);

  return (
    <StatusContext.Provider value={{ hydrated, online, syncStatus, syncError }}>
      {children}
    </StatusContext.Provider>
  );
}
