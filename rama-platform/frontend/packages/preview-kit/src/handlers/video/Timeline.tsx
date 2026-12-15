import type { ChangeEvent } from "react";
import { formatTime } from "../shared/media";

export interface TimelineProps {
  time: number;
  duration: number;
  onSeek: (time: number) => void;
  className?: string;
}

/** Accessible media seek bar that clamps values and handles unknown durations. */
export function Timeline({ time, duration, onSeek, className }: TimelineProps) {
  const safeDuration = Number.isFinite(duration) && duration > 0 ? duration : 0;
  const safeTime = Math.max(0, Math.min(safeDuration, Number.isFinite(time) ? time : 0));
  const onChange = (event: ChangeEvent<HTMLInputElement>) => onSeek(Number(event.currentTarget.value));
  return (
    <input
      type="range"
      className={className}
      aria-label="Seek video"
      aria-valuetext={`${formatTime(safeTime)} of ${formatTime(safeDuration)}`}
      min={0}
      max={safeDuration || 1}
      step="any"
      value={safeDuration ? safeTime : 0}
      disabled={!safeDuration}
      onChange={onChange}
    />
  );
}
