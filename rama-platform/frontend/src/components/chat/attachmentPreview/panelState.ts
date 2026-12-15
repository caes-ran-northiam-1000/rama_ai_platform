import type { MessageAttachment } from "../../../types";

/**
 * All state the preview panel owns, in one place. Load results are tagged with the attachment
 * they belong to, so a slow response for an earlier attachment can't overwrite the current one.
 */
export interface PanelState {
  attachmentId: string | null;
  load: {
    status: "idle" | "loading" | "ready" | "error";
    metadata: MessageAttachment | null;
    error: string | null;
  };
  width: number | null;
  fullscreen: boolean;
  /** Attachment chosen for side-by-side comparison, or null when comparing is off. */
  compareWithId: string | null;
}

export type PanelAction =
  | { type: "open"; attachmentId: string }
  | { type: "loaded"; attachmentId: string; metadata: MessageAttachment }
  | { type: "load_failed"; attachmentId: string; message: string }
  | { type: "set_width"; width: number }
  | { type: "toggle_fullscreen" }
  | { type: "start_compare"; attachmentId: string }
  | { type: "stop_compare" };

export const INITIAL_PANEL_STATE: PanelState = {
  attachmentId: null,
  load: { status: "idle", metadata: null, error: null },
  width: null,
  fullscreen: false,
  compareWithId: null,
};

export function panelReducer(state: PanelState, action: PanelAction): PanelState {
  switch (action.type) {
    case "open": {
      if (action.attachmentId === state.attachmentId) return state;
      // A new attachment starts clean. Size and fullscreen are the person's preference, so they stay.
      return {
        ...state,
        attachmentId: action.attachmentId,
        load: { status: "loading", metadata: null, error: null },
        compareWithId: null,
      };
    }
    case "loaded":
      if (action.attachmentId !== state.attachmentId) return state;
      return { ...state, load: { status: "ready", metadata: action.metadata, error: null } };
    case "load_failed":
      if (action.attachmentId !== state.attachmentId) return state;
      return { ...state, load: { status: "error", metadata: null, error: action.message } };
    case "set_width":
      return state.width === action.width ? state : { ...state, width: action.width };
    case "toggle_fullscreen":
      return { ...state, fullscreen: !state.fullscreen };
    case "start_compare":
      if (action.attachmentId === state.attachmentId) return state;
      return { ...state, compareWithId: action.attachmentId };
    case "stop_compare":
      return state.compareWithId === null ? state : { ...state, compareWithId: null };
  }
}

/** Keeps a panel width within the bounds the layout allows. */
export function clampWidth(width: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, width));
}
