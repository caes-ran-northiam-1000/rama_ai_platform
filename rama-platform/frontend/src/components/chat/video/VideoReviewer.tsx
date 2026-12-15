import { useMemo, useState, type FormEvent } from "react";
import { formatTime, parseTime, useViewerSession, type CompanionProps } from "preview-kit";
import { useAttachmentPreview } from "../attachmentPreview/AttachmentContext";
import { buildVideoAskPayload } from "../askClaude/buildAskPayload";
import { useVideoAnalysis } from "./useVideoAnalysis";
import { useVideoNotes } from "./useVideoNotes";
import { NOTE_MAX_LENGTH } from "./notesModel";
import { cuesToSrt, cuesToVtt, downloadText, notesToCues, notesToMarkdown, segmentsToCues } from "./notesExport";
import styles from "./VideoReviewer.module.css";

/**
 * Timeline review for a video: background analysis, keyframes, a transcript that follows
 * playback, and timestamped notes saved on the server. Mounted by the library beside the player.
 */
export function VideoReviewer({ session }: CompanionProps) {
  const { attachment, askClaude } = useAttachmentPreview();
  const snapshot = useViewerSession(session);
  const analysis = useVideoAnalysis(attachment.id);
  const notes = useVideoNotes(attachment.id);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState("");
  const [timeDraft, setTimeDraft] = useState<string | null>(null);
  const [askBusy, setAskBusy] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);

  const ready = analysis.state.phase === "ready" ? analysis.state.analysis : null;
  const needle = query.trim().toLowerCase();
  const baseName = attachment.name.replace(/\.[^.]+$/, "") || "video";

  const frames = useMemo(
    () => (ready ? ready.frames.filter((f) => !needle || formatTime(f.timestamp).includes(needle)) : []),
    [ready, needle],
  );
  const segments = useMemo(
    () => (ready ? ready.segments.filter((s) => !needle || s.text.toLowerCase().includes(needle)) : []),
    [ready, needle],
  );

  const addNote = (event: FormEvent) => {
    event.preventDefault();
    const text = draft.trim();
    if (!text) return;
    // An explicit time typed by the reviewer wins over the current playback position
    const typed = timeDraft === null ? null : parseTime(timeDraft);
    void notes.add(typed ?? snapshot.time, text);
    setDraft("");
    setTimeDraft(null);
  };

  const exportNotes = (format: "srt" | "vtt" | "md") => {
    const cues = notesToCues(notes.notes, ready?.duration);
    if (format === "md") downloadText(`${baseName}-notes.md`, "text/markdown", notesToMarkdown(attachment.name, notes.notes));
    else if (format === "srt") downloadText(`${baseName}-notes.srt`, "application/x-subrip", cuesToSrt(cues));
    else downloadText(`${baseName}-notes.vtt`, "text/vtt", cuesToVtt(cues));
  };

  const exportTranscript = (format: "srt" | "vtt") => {
    if (!ready) return;
    const cues = segmentsToCues(ready);
    if (format === "srt") downloadText(`${baseName}-transcript.srt`, "application/x-subrip", cuesToSrt(cues));
    else downloadText(`${baseName}-transcript.vtt`, "text/vtt", cuesToVtt(cues));
  };

  const askAboutVideo = async () => {
    if (!askClaude || askBusy) return;
    setAskBusy(true);
    setAskError(null);
    try {
      await askClaude(buildVideoAskPayload({ attachment, analysis: ready, notes: notes.notes }));
    } catch (cause) {
      setAskError(cause instanceof Error ? cause.message : "The video context could not be added to the composer.");
    } finally {
      setAskBusy(false);
    }
  };

  const phase = analysis.state.phase;

  return (
    <section className={styles.root} aria-label="Video review">
      <div className={styles.row}>
        {phase !== "running" && (
          <button type="button" className={styles.primary} onClick={analysis.start}>
            {ready ? "Refresh timeline" : "Analyze video timeline"}
          </button>
        )}
        {phase === "running" && (
          <>
            <span className={styles.muted} role="status">Analyzing in the background…</span>
            <button type="button" className={styles.button} onClick={analysis.cancel}>Cancel</button>
          </>
        )}
        {askClaude && (
          <button type="button" className={styles.button} onClick={() => void askAboutVideo()} disabled={askBusy}>
            {askBusy ? "Preparing…" : "Ask Claude about this video"}
          </button>
        )}
      </div>

      {phase === "running" && (
        analysis.state.phase === "running" && analysis.state.progress !== null ? (
          <progress className={styles.progress} max={1} value={analysis.state.progress} aria-label="Analysis progress">
            {Math.round(analysis.state.progress * 100)}%
          </progress>
        ) : (
          <progress className={styles.progress} aria-label="Analysis in progress" />
        )
      )}
      {phase === "failed" && (
        <p className={styles.error} role="alert">{analysis.state.phase === "failed" ? analysis.state.message : ""}</p>
      )}
      {phase === "cancelled" && <p className={styles.muted} role="status">Analysis cancelled.</p>}
      {askError && <p className={styles.error} role="alert">{askError}</p>}

      {ready && (
        <>
          <p className={styles.muted}>
            {formatTime(ready.duration)} · {ready.frames.length} keyframes · {ready.scenes.length} scene changes
            {ready.dropped > 0 && ` · ${ready.dropped} unreadable ${ready.dropped === 1 ? "entry" : "entries"} skipped`}
          </p>
          <input
            type="search"
            className={styles.input}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search transcript or moments…"
            aria-label="Search video timeline"
          />

          {frames.length > 0 && (
            <div className={styles.keyframes} aria-label="Video keyframes">
              {frames.map((frame, index) => (
                <button key={`${frame.timestamp}-${index}`} type="button" onClick={() => session.seek(frame.timestamp)}
                  title={`Seek to ${formatTime(frame.timestamp)}`}>
                  <img src={`data:${frame.mimeType};base64,${frame.data}`} alt={`Keyframe at ${formatTime(frame.timestamp)}`} />
                  <span>{formatTime(frame.timestamp)}</span>
                </button>
              ))}
            </div>
          )}

          {ready.segments.length > 0 ? (
            <div className={styles.transcript} aria-label="Timestamped transcript">
              {segments.map((segment, index) => {
                const active = snapshot.time >= segment.start && snapshot.time <= segment.end;
                return (
                  <button key={`${segment.start}-${index}`} type="button" aria-current={active ? "time" : undefined}
                    onClick={() => session.seek(segment.start)}>
                    <time>{formatTime(segment.start)}</time>
                    <span>{segment.text}</span>
                  </button>
                );
              })}
            </div>
          ) : (
            <p className={styles.muted}>No speech transcript was available for this clip.</p>
          )}

          {ready.segments.length > 0 && (
            <div className={styles.row}>
              <span className={styles.muted}>Export transcript:</span>
              <button type="button" className={styles.button} onClick={() => exportTranscript("srt")}>SRT</button>
              <button type="button" className={styles.button} onClick={() => exportTranscript("vtt")}>WebVTT</button>
            </div>
          )}
        </>
      )}

      <section className={styles.notes} aria-label="Timestamped video notes">
        <h3 className={styles.heading}>Timestamped notes</h3>
        {notes.status === "loading" && <p className={styles.muted} role="status">Loading notes…</p>}
        {notes.status === "error" && <p className={styles.error} role="alert">{notes.error}</p>}
        {notes.notice && <p className={styles.muted} role="status">{notes.notice}</p>}
        {notes.error && notes.status !== "error" && <p className={styles.error} role="alert">{notes.error}</p>}

        <form className={styles.noteForm} onSubmit={addNote}>
          <label className="sr-only" htmlFor="video-note-text">Add a note at the current playback time</label>
          <input id="video-note-text" className={styles.input} value={draft} maxLength={NOTE_MAX_LENGTH}
            onChange={(event) => setDraft(event.target.value)} placeholder="Note about this moment…" />
          <label className={styles.timeLabel}>
            <span className="sr-only">Note time</span>
            <input className={styles.timeInput} value={timeDraft ?? formatTime(snapshot.time)}
              onChange={(event) => setTimeDraft(event.target.value)} onFocus={() => setTimeDraft(formatTime(snapshot.time))}
              aria-label="Note time" inputMode="numeric" />
          </label>
          <button className={styles.primary} type="submit" disabled={!draft.trim()}>Add note</button>
        </form>

        {notes.notes.length > 0 ? (
          <ul className={styles.noteList}>
            {notes.notes.map((note) => (
              <li key={note.id} className={note.pending ? styles.pending : undefined}>
                <button type="button" className={styles.text} onClick={() => session.seek(note.timestamp)}>
                  {formatTime(note.timestamp)}
                </button>
                <span className={styles.noteText}>{note.text}</span>
                <button type="button" className={styles.danger} aria-label={`Delete note: ${note.text}`}
                  onClick={() => void notes.remove(note.id)} disabled={note.pending}>Remove</button>
              </li>
            ))}
          </ul>
        ) : (
          notes.status === "ready" && <p className={styles.muted}>Notes are saved to your account and follow this video.</p>
        )}

        {notes.notes.some((n) => !n.pending) && (
          <div className={styles.row}>
            <span className={styles.muted}>Export notes:</span>
            <button type="button" className={styles.button} onClick={() => exportNotes("srt")}>SRT</button>
            <button type="button" className={styles.button} onClick={() => exportNotes("vtt")}>WebVTT</button>
            <button type="button" className={styles.button} onClick={() => exportNotes("md")}>Markdown</button>
          </div>
        )}
      </section>
    </section>
  );
}
