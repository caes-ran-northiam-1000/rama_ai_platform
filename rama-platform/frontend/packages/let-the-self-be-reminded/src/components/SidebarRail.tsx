import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { ChevronDown, ChevronUp, FileUp, LayoutList, Plus, Star } from 'lucide-react';
import { importListMarkdown } from '../features/lists/actions';
import { useListStore } from '../features/lists/listStore';
import { isListNameTaken } from '../features/lists/selectors';
import { MAX_LIST_NAME, normalizeListName } from '../features/lists/types';
import { useReminderStore } from '../features/reminders/reminderStore';
import { countsByList } from '../features/reminders/selectors';
import type { View } from '../features/views/types';
import { useViewStore } from '../features/views/viewStore';
import { todayLocalISO } from '../lib/dates';
import { focusQuickEntry } from '../lib/focus';
import { notify } from '../lib/toast';
import { useOutsideClick } from '../lib/useOutsideClick';

interface SidebarRailProps {
  open: boolean;
  /** Increment to open the "new list" form from elsewhere in the app. */
  createListRequest: number;
  /** Called after a selection so the drawer can close on small screens. */
  onNavigate: () => void;
}

export function SidebarRail({ open, createListRequest, onNavigate }: SidebarRailProps) {
  const lists = useListStore((s) => s.lists);
  const addList = useListStore((s) => s.addList);
  const moveList = useListStore((s) => s.moveList);
  const reminders = useReminderStore((s) => s.reminders);
  const view = useViewStore((s) => s.view);
  const setView = useViewStore((s) => s.setView);

  const [menuOpen, setMenuOpen] = useState(false);
  const [listsExpanded, setListsExpanded] = useState(true);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState('');
  const menuRef = useRef<HTMLDivElement>(null);
  const nameInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const lastRequest = useRef(createListRequest);

  useOutsideClick(menuRef, () => setMenuOpen(false), menuOpen);

  useEffect(() => {
    if (createListRequest === lastRequest.current) return;
    lastRequest.current = createListRequest;
    setListsExpanded(true);
    setCreating(true);
  }, [createListRequest]);

  useEffect(() => {
    if (creating) nameInputRef.current?.focus();
  }, [creating]);

  const today = todayLocalISO();
  const all = useMemo(() => Object.values(reminders), [reminders]);
  const counts = useMemo(() => countsByList(all, today), [all, today]);
  const totalCount = all.length;
  const pinnedTotal = all.reduce((n, r) => (r.pinned ? n + 1 : n), 0);

  const select = (next: View) => {
    setView(next);
    onNavigate();
  };

  const handleNewReminder = () => {
    setMenuOpen(false);
    if (lists.length === 0) {
      setListsExpanded(true);
      setCreating(true);
      return;
    }
    if (view.type === 'pinned') setView({ type: 'all' });
    onNavigate();
    requestAnimationFrame(() => {
      focusQuickEntry();
    });
  };

  const handleNewList = () => {
    setMenuOpen(false);
    setListsExpanded(true);
    setCreating(true);
  };

  const submitName = () => {
    const clean = normalizeListName(newName);
    if (!clean) return;
    if (isListNameTaken(lists, clean)) {
      notify('A list with that name already exists.');
      return;
    }
    if (addList(clean)) setNewName('');
  };

  const cancelCreate = () => {
    setNewName('');
    setCreating(false);
  };

  const handleImport = async (file: File) => {
    const text = await file.text();
    importListMarkdown(text, file.name.replace(/\.md$/i, ''));
  };

  const handleListKey = (event: KeyboardEvent<HTMLButtonElement>, listId: string) => {
    if (!event.altKey) return;
    if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
      event.preventDefault();
      const direction: -1 | 1 = event.key === 'ArrowUp' ? -1 : 1;
      moveList(listId, direction);
    }
  };

  return (
    <aside id="sidebar" className="sidebar" data-open={open} aria-label="Views and lists">
      <div className="sidebar__create" ref={menuRef}>
        <button
          className="pill-btn"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((o) => !o)}
        >
          <Plus size={16} aria-hidden="true" /> Create
        </button>
        {menuOpen && (
          <div className="menu" role="menu">
            <button role="menuitem" className="menu__item" onClick={handleNewReminder}>
              New reminder
            </button>
            <button role="menuitem" className="menu__item" onClick={handleNewList}>
              New list
            </button>
          </div>
        )}
      </div>

      <nav aria-label="Views">
        <ul className="nav-list">
          <li>
            <button
              className="nav-item"
              aria-current={view.type === 'all' ? 'page' : undefined}
              onClick={() => select({ type: 'all' })}
            >
              <span className="truncate">
                <LayoutList size={14} aria-hidden="true" className="nav-icon" /> All reminders
              </span>
              <span className="count">{totalCount}</span>
            </button>
          </li>
          <li>
            <button
              className="nav-item"
              aria-current={view.type === 'pinned' ? 'page' : undefined}
              onClick={() => select({ type: 'pinned' })}
            >
              <span className="truncate">
                <Star size={14} aria-hidden="true" className="nav-icon" /> Pinned / Anchor
              </span>
              <span className="count">{pinnedTotal}</span>
            </button>
          </li>
        </ul>
      </nav>

      <nav aria-label="Lists" className="lists-nav">
        <button
          className="section-toggle"
          aria-expanded={listsExpanded}
          aria-controls="list-items"
          onClick={() => setListsExpanded((e) => !e)}
        >
          <span>Lists</span>
          {listsExpanded ? <ChevronUp size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
        </button>

        {listsExpanded && (
          <div id="list-items">
            <ul className="nav-list">
              {lists.map((list) => {
                const count = counts[list.id] ?? { total: 0, open: 0 };
                const active = view.type === 'list' && view.listId === list.id;
                return (
                  <li key={list.id}>
                    <button
                      className="nav-item"
                      aria-current={active ? 'page' : undefined}
                      title={`${count.open} open of ${count.total}. Alt+Arrow keys reorder.`}
                      onClick={() => select({ type: 'list', listId: list.id })}
                      onKeyDown={(event) => handleListKey(event, list.id)}
                    >
                      <span className="truncate">
                        {list.color && <span className="swatch" data-color={list.color} aria-hidden="true" />}
                        {list.name}
                      </span>
                      <span className="count">{count.total}</span>
                    </button>
                  </li>
                );
              })}
              {lists.length === 0 && <li className="nav-empty">No lists yet</li>}
            </ul>

            {creating ? (
              <div className="new-list">
                <input
                  ref={nameInputRef}
                  className="input"
                  type="text"
                  aria-label="New list name"
                  placeholder="List name"
                  value={newName}
                  maxLength={MAX_LIST_NAME}
                  onChange={(e) => setNewName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      submitName();
                    } else if (e.key === 'Escape') {
                      cancelCreate();
                    }
                  }}
                />
              </div>
            ) : (
              <button className="text-btn" onClick={() => setCreating(true)}>
                <Plus size={14} aria-hidden="true" /> Create new list
              </button>
            )}

            <button className="text-btn" onClick={() => fileInputRef.current?.click()}>
              <FileUp size={14} aria-hidden="true" /> Import Markdown
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".md,text/markdown,text/plain"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (file) void handleImport(file);
              }}
            />
          </div>
        )}
      </nav>
    </aside>
  );
}
