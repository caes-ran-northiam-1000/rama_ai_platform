import { useEffect, useMemo, useState } from "react";
import { diffStats, lineDiff, type DiffOp } from "./lineDiff";
import styles from "./CompareView.module.css";
import type { MessageAttachment } from "../../../types";

/** Text larger than this isn't compared line by line. */
const MAX_TEXT_BYTES = 512 * 1024;

type Kind = "text" | "image" | "unsupported";

export function compareKind(mediaType: string): Kind {
  const type = mediaType.toLowerCase();
  if (type.startsWith("image/")) return "image";
  if (type.startsWith("text/") || type === "application/json" || type === "application/xml") return "text";
  return "unsupported";
}

export interface CompareViewProps {
  left: MessageAttachment;
  right: MessageAttachment;
  leftUrl: string;
  rightUrl: string;
  onClose: () => void;
}

/** Compares two attachments: a line diff for text, and a movable slider for images. */
export function CompareView({ left, right, leftUrl, rightUrl, onClose }: CompareViewProps) {
  const leftKind = compareKind(left.media_type);
  const rightKind = compareKind(right.media_type);

  let body: React.ReactNode;
  if (leftKind !== rightKind || leftKind === "unsupported") {
    body = <p className={styles.notice} role="status">Compare works for two text files or two images.</p>;
  } else if (leftKind === "image") {
    body = <ImageSlider leftUrl={leftUrl} rightUrl={rightUrl} leftName={left.name} rightName={right.name} />;
  } else {
    body = <TextDiff left={left} right={right} leftUrl={leftUrl} rightUrl={rightUrl} />;
  }

  return (
    <section className={styles.root} aria-label="Compare attachments">
      <header className={styles.header}>
        <span className={styles.names}>
          <strong>{left.name}</strong> <span aria-hidden="true">↔</span> <strong>{right.name}</strong>
        </span>
        <button type="button" className={styles.button} onClick={onClose}>Stop comparing</button>
      </header>
      <div className={styles.body}>{body}</div>
    </section>
  );
}

function TextDiff({ left, right, leftUrl, rightUrl }: Omit<CompareViewProps, "onClose">) {
  const [texts, setTexts] = useState<{ a: string; b: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (left.size > MAX_TEXT_BYTES || right.size > MAX_TEXT_BYTES) {
      setError("One of these files is too large to compare line by line.");
      return;
    }
    const controller = new AbortController();
    setTexts(null);
    setError(null);
    Promise.all([
      fetch(leftUrl, { credentials: "same-origin", signal: controller.signal }).then((r) => {
        if (!r.ok) throw new Error(`Could not load ${left.name}`);
        return r.text();
      }),
      fetch(rightUrl, { credentials: "same-origin", signal: controller.signal }).then((r) => {
        if (!r.ok) throw new Error(`Could not load ${right.name}`);
        return r.text();
      }),
    ])
      .then(([a, b]) => setTexts({ a, b }))
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setError(cause instanceof Error ? cause.message : "The files could not be compared.");
      });
    return () => controller.abort();
  }, [left.name, left.size, right.name, right.size, leftUrl, rightUrl]);

  const ops = useMemo<DiffOp[] | null>(() => {
    if (!texts) return null;
    return lineDiff(texts.a.split("\n"), texts.b.split("\n"));
  }, [texts]);

  if (error) return <p className={styles.notice} role="alert">{error}</p>;
  if (!texts) return <p className={styles.notice} role="status">Comparing…</p>;
  if (!ops) return <p className={styles.notice} role="status">These files are too long to compare line by line.</p>;

  const stats = diffStats(ops);
  return (
    <>
      <p className={styles.stats}>
        {stats.added === 0 && stats.removed === 0
          ? "The files are identical."
          : `${stats.added} line${stats.added === 1 ? "" : "s"} added, ${stats.removed} removed.`}
      </p>
      <ol className={styles.lines} aria-label="Line differences">
        {ops.map((op, index) => (
          <li key={index} className={styles[op.type]}>
            <span className={styles.marker} aria-hidden="true">
              {op.type === "add" ? "+" : op.type === "remove" ? "−" : " "}
            </span>
            <span className={styles.text}>{op.text || " "}</span>
          </li>
        ))}
      </ol>
    </>
  );
}

function ImageSlider({ leftUrl, rightUrl, leftName, rightName }: {
  leftUrl: string; rightUrl: string; leftName: string; rightName: string;
}) {
  const [position, setPosition] = useState(50);
  return (
    <div className={styles.slider}>
      <div className={styles.stage}>
        <img className={styles.image} src={rightUrl} alt={rightName} draggable={false} />
        <img
          className={styles.image}
          src={leftUrl}
          alt={leftName}
          draggable={false}
          style={{ clipPath: `inset(0 ${100 - position}% 0 0)` }}
        />
        <span className={styles.divider} style={{ left: `${position}%` }} aria-hidden="true" />
      </div>
      <label className={styles.sliderLabel}>
        <span>Show {leftName} ← → {rightName}</span>
        <input
          type="range"
          min={0}
          max={100}
          value={position}
          aria-label="Comparison position"
          onChange={(event) => setPosition(Number(event.target.value))}
        />
      </label>
    </div>
  );
}
