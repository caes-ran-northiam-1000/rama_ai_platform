import { Check, Moon, Search, Sun } from 'lucide-react';

interface AppHeaderProps {
  onToggleSidebar: () => void;
  onSearch: () => void;
  theme: 'dark' | 'light';
  onToggleTheme: () => void;
}

export function AppHeader({ onToggleSidebar, onSearch, theme, onToggleTheme }: AppHeaderProps) {
  return (
    <header className="app-header">
      <button
        className="icon-btn"
        onClick={onToggleSidebar}
        aria-label="Toggle sidebar"
        aria-keyshortcuts="["
      >
        <span className="sidebar-toggle-mark" aria-hidden="true">//</span>
      </button>

      <div className="brand">
        <span className="brand__mark" aria-hidden="true">
          <Check size={16} />
        </span>
        <h1 className="brand__title">Let the self be reminded</h1>
      </div>

      <div className="app-header__actions">
        <button className="icon-btn" onClick={onSearch} aria-label="Search reminders" aria-keyshortcuts="/">
          <Search size={18} aria-hidden="true" />
        </button>
        <button
          className="icon-btn"
          onClick={onToggleTheme}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? <Sun size={18} aria-hidden="true" /> : <Moon size={18} aria-hidden="true" />}
        </button>
      </div>
    </header>
  );
}
