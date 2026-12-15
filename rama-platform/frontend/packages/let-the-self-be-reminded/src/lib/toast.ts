import { create } from 'zustand';
import { createId } from './ids';

export interface ToastAction {
  label: string;
  onAction: () => void;
}

export interface ToastItem {
  id: string;
  message: string;
  action?: ToastAction;
}

interface ToastState {
  toasts: ToastItem[];
  show: (message: string, action?: ToastAction, durationMs?: number) => string;
  dismiss: (id: string) => void;
}

const DEFAULT_DURATION_MS = 5000;
const MAX_VISIBLE = 4;

export const useToastStore = create<ToastState>()((set, get) => ({
  toasts: [],
  show: (message, action, durationMs = DEFAULT_DURATION_MS) => {
    const id = createId();
    set((state) => ({ toasts: [...state.toasts, { id, message, action }].slice(-MAX_VISIBLE) }));
    window.setTimeout(() => get().dismiss(id), durationMs);
    return id;
  },
  dismiss: (id) => set((state) => ({ toasts: state.toasts.filter((t) => t.id !== id) })),
}));

/** Shows a short, quiet notification. */
export function notify(message: string, action?: ToastAction): string {
  return useToastStore.getState().show(message, action);
}
