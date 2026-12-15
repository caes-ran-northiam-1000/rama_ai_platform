import '../styles/tokens.css';
import '../styles/theme-dark.css';
import '../styles/theme-light.css';
import '../styles/global.css';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus } from 'lucide-react';
import { AppHeader } from '../components/AppHeader';
import { ReminderBoard } from '../components/ReminderBoard';
import { SearchDialog } from '../components/SearchDialog';
import { ShortcutHelp } from '../components/ShortcutHelp';
import { SidebarRail } from '../components/SidebarRail';
import { ToastViewport } from '../components/Toast';
import { useListStore } from '../features/lists/listStore';
import { useViewStore } from '../features/views/viewStore';
import { focusQuickEntry } from '../lib/focus';
import { useShortcuts } from '../lib/keyboard';
import { Providers } from './providers';
import { useAppStatus } from './status';
import { useHashRoute } from './routes';
import type { SnapshotBackend } from '../integration/backend';

export type ThemePreference = 'dark' | 'light' | 'system';
export interface AppProps {
  /** Initial theme. 'system' follows the OS preference live. Defaults to 'dark'. */
  theme?: ThemePreference;
  /** Optional host-owned sync adapter. Omit for private, device-only storage. */
  backend?: SnapshotBackend;
  /** Namespace local IndexedDB snapshots by the authenticated Rama user. */
  snapshotKey?: string;
}

type ResolvedTheme = 'dark' | 'light';

const DESKTOP_QUERY = '(min-width: 1024px)';
const LIGHT_QUERY = '(prefers-color-scheme: light)';

function matches(query: string): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(query).matches
    : false;
}

function systemTheme(): ResolvedTheme {
  return matches(LIGHT_QUERY) ? 'light' : 'dark';
}

export function App({ theme = 'dark', backend, snapshotKey }: AppProps) {
  return (
    <Providers backend={backend} snapshotKey={snapshotKey}>
      <Shell preference={theme} />
    </Providers>
  );
}

function Shell({ preference }: { preference: ThemePreference }) {
  const { online, syncStatus } = useAppStatus();
  const setView = useViewStore((s) => s.setView);
  const [themeOverride, setThemeOverride] = useState<ResolvedTheme | null>(null);
  const [liveSystemTheme, setLiveSystemTheme] = useState<ResolvedTheme>(systemTheme);
  const [sidebarOpen, setSidebarOpen] = useState(() => matches(DESKTOP_QUERY));
  const [searchOpen, setSearchOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [createListRequest, setCreateListRequest] = useState(0);

  // Follow OS theme changes while the app is set to 'system'.
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const query = window.matchMedia(LIGHT_QUERY);
    const onChange = () => setLiveSystemTheme(query.matches ? 'light' : 'dark');
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  const basePreference = preference === 'system' ? liveSystemTheme : preference;
  const theme = themeOverride ?? basePreference;

  useHashRoute();

  const toggleSidebar = useCallback(() => setSidebarOpen((open) => !open), []);
  const closeDrawerOnMobile = useCallback(() => {
    if (!matches(DESKTOP_QUERY)) setSidebarOpen(false);
  }, []);
  const requestCreateList = useCallback(() => {
    setSidebarOpen(true);
    setCreateListRequest((n) => n + 1);
  }, []);
  const openSearch = useCallback(() => setSearchOpen(true), []);
  const toggleHelp = useCallback(() => setHelpOpen((open) => !open), []);
  const toggleTheme = useCallback(
    () => setThemeOverride(theme === 'dark' ? 'light' : 'dark'),
    [theme],
  );

  const newReminder = useCallback(() => {
    if (useListStore.getState().lists.length === 0) {
      requestCreateList();
      return;
    }
    if (focusQuickEntry()) return;
    setView({ type: 'all' });
    requestAnimationFrame(() => {
      focusQuickEntry();
    });
  }, [requestCreateList, setView]);

  const shortcuts = useMemo(
    () => ({
      '/': openSearch,
      '[': toggleSidebar,
      '?': toggleHelp,
      n: newReminder,
      'shift+n': requestCreateList,
    }),
    [openSearch, toggleSidebar, toggleHelp, newReminder, requestCreateList],
  );
  useShortcuts(shortcuts);

  return (
    <div className="lsbr-root" data-theme={theme}>
      <a className="skip-link" href="#board">
        Skip to reminders
      </a>

      <AppHeader
        onToggleSidebar={toggleSidebar}
        onSearch={openSearch}
        theme={theme}
        onToggleTheme={toggleTheme}
      />

      {!online && (
        <div className="offline-banner" role="status">
          Offline. Your reminders are saved on this device.
        </div>
      )}

      {syncStatus === 'syncing' && <div className="sync-banner" role="status">Syncing securely to your Rama workspace…</div>}
      {syncStatus === 'error' && <div className="sync-banner sync-banner-error" role="status">Rama sync is paused; your local changes are saved and will retry.</div>}

      <div className="app-body">
        <SidebarRail
          open={sidebarOpen}
          createListRequest={createListRequest}
          onNavigate={closeDrawerOnMobile}
        />
        {sidebarOpen && (
          <button className="scrim" aria-label="Close sidebar" onClick={() => setSidebarOpen(false)} />
        )}
        <ReminderBoard onCreateList={requestCreateList} />
      </div>

      <button className="fab" aria-label="New reminder" onClick={newReminder}>
        <Plus size={24} aria-hidden="true" />
      </button>

      <SearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} />
      <ShortcutHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
      <ToastViewport />
    </div>
  );
}
