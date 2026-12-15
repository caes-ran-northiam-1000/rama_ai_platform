import { useEffect, useRef, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { useObjectUrl } from "../../hooks/useObjectUrl";
import { sourceName } from "../../utils/source";
import { formatTime } from "../shared/media";
import styles from "../shared/media.module.css";

const RATES = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;

export default function AudioPlayer({ source, onError, onReady }: ViewerProps) {
  const url = useObjectUrl(source);
  const name = sourceName(source);
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const [rate, setRate] = useState(1);
  const [loop, setLoop] = useState(false);

  useEffect(() => {
    if (audioRef.current) audioRef.current.volume = volume;
  }, [volume]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.playbackRate = rate;
  }, [rate]);

  function toggle() {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      void audio.play().catch(() => setPlaying(false));
    } else {
      audio.pause();
    }
  }

  function seek(value: number) {
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = value;
    setTime(value);
  }

  return (
    <div className={styles.player}>
      <div className={styles.stage}>
        <p className={styles.title}>{name}</p>
      </div>

      <audio
        ref={audioRef}
        src={url ?? undefined}
        preload="metadata"
        loop={loop}
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration;
          setDuration(Number.isFinite(d) ? d : 0);
          onReady?.();
        }}
        onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
        onError={() =>
          onError(new Error(`Couldn't play ${name}. This browser may not support the format.`))
        }
      />

      <div className={styles.controls}>
        <button type="button" className={styles.button} onClick={toggle}>
          {playing ? "Pause" : "Play"}
        </button>
        <input
          type="range"
          className={styles.range}
          aria-label="Seek"
          aria-valuetext={formatTime(time)}
          min={0}
          max={duration}
          step="any"
          value={time}
          onChange={(e) => seek(Number(e.target.value))}
        />
        <span className={styles.time}>
          {formatTime(time)} / {formatTime(duration)}
        </span>
        <label className={styles.label}>
          Volume
          <input
            type="range"
            className={styles.volume}
            aria-label="Volume"
            min={0}
            max={1}
            step={0.05}
            value={volume}
            onChange={(e) => setVolume(Number(e.target.value))}
          />
        </label>
        <select
          className={styles.select}
          aria-label="Playback speed"
          value={rate}
          onChange={(e) => setRate(Number(e.target.value))}
        >
          {RATES.map((r) => (
            <option key={r} value={r}>
              {r}×
            </option>
          ))}
        </select>
        <label className={styles.label}>
          <input type="checkbox" checked={loop} onChange={(e) => setLoop(e.target.checked)} />
          Loop
        </label>
      </div>
    </div>
  );
}
