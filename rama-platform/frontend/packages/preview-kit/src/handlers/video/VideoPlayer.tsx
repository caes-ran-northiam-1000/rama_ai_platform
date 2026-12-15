import { useEffect, useRef, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { useObjectUrl } from "../../hooks/useObjectUrl";
import { sourceName } from "../../utils/source";
import { formatTime } from "../shared/media";
import styles from "../shared/media.module.css";
import { Timeline } from "./Timeline";

const RATES = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;

export default function VideoPlayer({ source, onError, onReady, session }: ViewerProps) {
  const url = useObjectUrl(source);
  const name = sourceName(source);
  const containerRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(1);
  const [loop, setLoop] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const pipSupported = typeof document !== "undefined" && "pictureInPictureEnabled" in document;

  // Give the host access to the element so companions can seek and follow playback
  useEffect(() => {
    session?.attachMedia(videoRef.current);
    return () => session?.attachMedia(null);
  }, [session]);

  useEffect(() => {
    if (videoRef.current) videoRef.current.volume = volume;
  }, [volume]);

  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = rate;
  }, [rate]);

  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === containerRef.current);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  function toggle() {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) {
      void video.play().catch(() => setPlaying(false));
    } else {
      video.pause();
    }
  }

  function seek(value: number) {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = value;
    setTime(value);
    session?.setTime(value);
  }

  function toggleFullscreen() {
    if (document.fullscreenElement) {
      void document.exitFullscreen();
    } else {
      void containerRef.current?.requestFullscreen();
    }
  }

  async function togglePip() {
    const video = videoRef.current;
    if (!video) return;
    try {
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
      } else {
        await video.requestPictureInPicture();
      }
    } catch {
      // The browser refused PiP (often a user-gesture or permissions issue). Nothing to show.
    }
  }

  return (
    <div className={styles.player} ref={containerRef}>
      <div className={styles.stage}>
        <video
          ref={videoRef}
          className={styles.video}
          src={url ?? undefined}
          preload="metadata"
          playsInline
          loop={loop}
          muted={muted}
          onClick={toggle}
          onLoadedMetadata={(e) => {
            const d = e.currentTarget.duration;
            setDuration(Number.isFinite(d) ? d : 0);
            onReady?.();
          }}
          onTimeUpdate={(e) => {
            setTime(e.currentTarget.currentTime);
            session?.setTime(e.currentTarget.currentTime);
          }}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onEnded={() => setPlaying(false)}
          onError={() =>
            onError(new Error(`Couldn't play ${name}. This browser may not support the format.`))
          }
        />
      </div>

      <div className={styles.controls}>
        <button type="button" className={styles.button} onClick={toggle}>
          {playing ? "Pause" : "Play"}
        </button>
        <Timeline className={styles.range} time={time} duration={duration} onSeek={seek} />
        <span className={styles.time}>
          {formatTime(time)} / {formatTime(duration)}
        </span>
        <button
          type="button"
          className={styles.button}
          aria-pressed={muted}
          onClick={() => setMuted((m) => !m)}
        >
          {muted ? "Unmute" : "Mute"}
        </button>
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
        {pipSupported && (
          <button type="button" className={styles.button} onClick={togglePip}>
            Picture in picture
          </button>
        )}
        <button type="button" className={styles.button} onClick={toggleFullscreen}>
          {fullscreen ? "Exit fullscreen" : "Fullscreen"}
        </button>
      </div>
    </div>
  );
}
