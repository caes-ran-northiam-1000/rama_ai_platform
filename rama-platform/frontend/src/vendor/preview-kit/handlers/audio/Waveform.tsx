import type { KeyboardEvent, PointerEvent } from "react";

export interface WaveformProps {
  /** Normalized peak values from 0 to 1. */
  peaks: readonly number[];
  progress: number;
  onSeek: (fraction: number) => void;
  label?: string;
}

/** A lightweight, keyboard-operable waveform rail. Peak data is supplied by the caller. */
export function Waveform({ peaks, progress, onSeek, label = "Audio position" }: WaveformProps) {
  const normalizedProgress = Math.max(0, Math.min(1, progress));
  const seekAt = (clientX: number, currentTarget: HTMLElement) => {
    const bounds = currentTarget.getBoundingClientRect();
    if (bounds.width > 0) onSeek(Math.max(0, Math.min(1, (clientX - bounds.left) / bounds.width)));
  };
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    let next = normalizedProgress;
    if (event.key === "ArrowLeft" || event.key === "ArrowDown") next -= 0.02;
    else if (event.key === "ArrowRight" || event.key === "ArrowUp") next += 0.02;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = 1;
    else return;
    event.preventDefault();
    onSeek(Math.max(0, Math.min(1, next)));
  };
  return (
    <div
      role="slider"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(normalizedProgress * 100)}
      aria-valuetext={`${Math.round(normalizedProgress * 100)}%`}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onPointerDown={(event: PointerEvent<HTMLDivElement>) => seekAt(event.clientX, event.currentTarget)}
      style={{ display: "flex", alignItems: "center", gap: 2, height: 36, cursor: "pointer" }}
    >
      {peaks.map((peak, index) => (
        <span
          key={index}
          aria-hidden="true"
          style={{
            flex: 1,
            minWidth: 1,
            height: `${Math.max(6, Math.min(100, peak * 100))}%`,
            borderRadius: 2,
            background: (index + 0.5) / Math.max(1, peaks.length) <= normalizedProgress
              ? "var(--pk-focus, currentColor)"
              : "var(--pk-border, currentColor)",
          }}
        />
      ))}
    </div>
  );
}
