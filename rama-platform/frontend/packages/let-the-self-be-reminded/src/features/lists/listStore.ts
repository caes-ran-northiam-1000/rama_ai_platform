import { create } from 'zustand';
import { createId } from '../../lib/ids';
import type { ListId } from '../reminders/types';
import { isListNameTaken, sortLists } from './selectors';
import { normalizeListName, type List, type ListColor } from './types';

interface ListState {
  lists: List[];
  hydrate: (items: List[]) => void;
  /** Returns the new id, or null for a blank or duplicate name. */
  addList: (name: string) => ListId | null;
  /** Returns false for a blank or duplicate name. */
  renameList: (id: ListId, name: string) => boolean;
  setListColor: (id: ListId, color: ListColor | undefined) => void;
  deleteList: (id: ListId) => List | undefined;
  moveList: (id: ListId, direction: -1 | 1) => void;
}

function renumber(lists: List[]): List[] {
  return lists.map((list, index) => ({ ...list, position: index }));
}

export const useListStore = create<ListState>()((set, get) => ({
  lists: [],

  hydrate: (items) => set({ lists: renumber(sortLists(items)) }),

  addList: (name) => {
    const clean = normalizeListName(name);
    if (!clean || isListNameTaken(get().lists, clean)) return null;
    const id = createId();
    const now = new Date().toISOString();
    set((state) => ({
      lists: [
        ...state.lists,
        { id, name: clean, position: state.lists.length, createdAt: now, updatedAt: now },
      ],
    }));
    return id;
  },

  renameList: (id, name) => {
    const clean = normalizeListName(name);
    if (!clean || isListNameTaken(get().lists, clean, id)) return false;
    set((state) => ({
      lists: state.lists.map((list) => (list.id === id ? { ...list, name: clean, updatedAt: new Date().toISOString() } : list)),
    }));
    return true;
  },

  setListColor: (id, color) => {
    set((state) => ({
      lists: state.lists.map((list) => (list.id === id ? { ...list, color, updatedAt: new Date().toISOString() } : list)),
    }));
  },

  deleteList: (id) => {
    const existing = get().lists.find((list) => list.id === id);
    if (!existing) return undefined;
    set((state) => ({ lists: renumber(state.lists.filter((list) => list.id !== id)) }));
    return existing;
  },

  moveList: (id, direction) => {
    set((state) => {
      const index = state.lists.findIndex((list) => list.id === id);
      const target = index + direction;
      if (index < 0 || target < 0 || target >= state.lists.length) return state;
      const next = [...state.lists];
      [next[index], next[target]] = [next[target], next[index]];
      const now = new Date().toISOString();
      return { lists: renumber(next.map((list) => ({ ...list, updatedAt: now }))) };
    });
  },
}));
