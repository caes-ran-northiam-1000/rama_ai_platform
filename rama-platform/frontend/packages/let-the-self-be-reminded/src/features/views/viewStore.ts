import { create } from 'zustand';
import type { View } from './types';

interface ViewState {
  view: View;
  /** A reminder to scroll to and highlight after the board re-renders. */
  pendingFocusId: string | null;
  setView: (view: View) => void;
  requestFocus: (reminderId: string) => void;
  clearFocus: () => void;
}

export const useViewStore = create<ViewState>()((set) => ({
  view: { type: 'all' },
  pendingFocusId: null,
  setView: (view) => set({ view }),
  requestFocus: (reminderId) => set({ pendingFocusId: reminderId }),
  clearFocus: () => set({ pendingFocusId: null }),
}));
