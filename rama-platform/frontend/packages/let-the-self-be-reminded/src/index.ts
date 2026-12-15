// Library entry point. Import from here to embed the app in another React + Vite app.
export { App as LetTheSelfBeReminded } from './app/App';
export type { AppProps, ThemePreference } from './app/App';

export { useReminderStore } from './features/reminders/reminderStore';
export { useListStore } from './features/lists/listStore';
export { useViewStore } from './features/views/viewStore';
export { isAcknowledged, countsByList, visibleColumns, searchReminders } from './features/reminders/selectors';

export type { Reminder, ReminderId, ListId } from './features/reminders/types';
export type { List } from './features/lists/types';
export type { View } from './features/views/types';
export { localOnlyBackend } from './integration/backend';
export type { SnapshotBackend, SyncStatus } from './integration/backend';
export { createRamaSnapshotBackend, mergeSnapshots, REMINDER_APP_ID } from './integration/rama';
export type { RamaArtifact, RamaArtifactClient } from './integration/rama';
export type { Snapshot } from './lib/db';
export { readIntegrationConfig } from './integration/config';
export type { IntegrationMode } from './integration/config';
