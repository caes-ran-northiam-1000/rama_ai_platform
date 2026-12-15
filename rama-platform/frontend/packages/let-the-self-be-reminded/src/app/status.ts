import { createContext, useContext } from 'react';
import type { SyncStatus } from '../integration/backend';

export interface AppStatus {
  /** True once saved data has been loaded (or confirmed absent). */
  hydrated: boolean;
  online: boolean;
  syncStatus: SyncStatus;
  syncError: boolean;
}

export const StatusContext = createContext<AppStatus>({ hydrated: false, online: true, syncStatus: 'disabled', syncError: false });

export function useAppStatus(): AppStatus {
  return useContext(StatusContext);
}
