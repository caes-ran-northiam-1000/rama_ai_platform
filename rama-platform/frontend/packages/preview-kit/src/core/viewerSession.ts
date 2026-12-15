import { useSyncExternalStore } from "react";
import type { ControlsPlacement, ViewerControls } from "../types/handler";

export interface ViewerSessionSnapshot {
  placement: ControlsPlacement;
  /** Controls the mounted viewer currently offers, or null when none. */
  controls: ViewerControls | null;
  /** True while a media element (audio or video) is attached. */
  hasMedia: boolean;
  /** Current playback position in seconds, for media viewers. */
  time: number;
  /** The most recent crop the image viewer produced, if any. */
  crop: Blob | null;
}

/**
 * Shared state between one viewer and its host. A new session is created for
 * each source, so controls, media, and crops from a previous file can't leak
 * into the next one.
 */
export interface ViewerSession {
  readonly placement: ControlsPlacement;
  getSnapshot(): ViewerSessionSnapshot;
  subscribe(listener: () => void): () => void;

  // Viewer side
  setControls(controls: ViewerControls | null): void;
  attachMedia(media: HTMLMediaElement | null): void;
  setTime(seconds: number): void;
  publishCrop(blob: Blob | null): void;

  // Host side
  seek(seconds: number): void;
}

export function createViewerSession(placement: ControlsPlacement = "inline"): ViewerSession {
  let snapshot: ViewerSessionSnapshot = {
    placement,
    controls: null,
    hasMedia: false,
    time: 0,
    crop: null,
  };
  let media: HTMLMediaElement | null = null;
  const listeners = new Set<() => void>();

  const update = (patch: Partial<ViewerSessionSnapshot>) => {
    const next = { ...snapshot, ...patch };
    const changed = (Object.keys(patch) as (keyof ViewerSessionSnapshot)[]).some(
      (key) => !Object.is(snapshot[key], next[key]),
    );
    if (!changed) return;
    snapshot = next;
    listeners.forEach((listener) => listener());
  };

  return {
    placement,
    getSnapshot: () => snapshot,
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },

    setControls(controls) {
      update({ controls });
    },

    attachMedia(element) {
      media = element;
      update({ hasMedia: element !== null, time: element?.currentTime ?? 0 });
    },

    setTime(seconds) {
      if (!Number.isFinite(seconds)) return;
      update({ time: Math.max(0, seconds) });
    },

    publishCrop(blob) {
      update({ crop: blob });
    },

    seek(seconds) {
      if (!media || !Number.isFinite(seconds)) return;
      media.currentTime = Math.max(0, seconds);
      void media.play().catch(() => {
        // Autoplay can be blocked; seeking still happened.
      });
      update({ time: Math.max(0, seconds) });
    },
  };
}

/** Subscribes a component to a session. Re-renders only when the snapshot changes. */
export function useViewerSession(session: ViewerSession): ViewerSessionSnapshot {
  return useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);
}
