import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from "react";
import type { MessageAttachment } from "../../types";
import { useAppActions, useAppState } from "../../lib/store/AppStore";
import { api } from "../../lib/api/client";
import {
  PreviewPane,
  ViewerControlsBar,
  createViewerSession,
  formatBytes,
  type PreviewSource,
} from "preview-kit";
import Icon from "../common/Icon";
import { INITIAL_PANEL_STATE, clampWidth, panelReducer } from "./attachmentPreview/panelState";
import {
  AttachmentPreviewContext,
  type AttachmentPreviewContextValue,
} from "./attachmentPreview/AttachmentContext";
import { COMPANIONS } from "./attachmentPreview/companions";
import { CompareView } from "./compare/CompareView";
import { buildFileAskPayload, type AskPayload } from "./askClaude/buildAskPayload";
import "./attachment-preview.css";

/** Text files up to this size are read and sent with an "ask Claude" request. */
const TEXT_EXCERPT_BYTES = 64 * 1024;

export interface AttachmentPreviewPanelProps {
  /** Other attachments in this conversation, offered for side-by-side comparison. */
  conversationAttachments?: MessageAttachment[];
  /** Receives a prepared message context for the composer. Omit to hide "Ask Claude". */
  onAskClaude?: (payload: AskPayload) => void | Promise<void>;
}

function attachmentKind(attachment: MessageAttachment): string {
  const type = attachment.media_type.toLowerCase();
  if (type.startsWith("image/")) return "Image";
  if (type.startsWith("video/")) return "Video";
  if (type.startsWith("audio/")) return "Audio";
  if (type === "application/pdf") return "PDF document";
  if (type.startsWith("text/")) return "Text document";
  return "File";
}

function maxPreviewWidth(): number {
  const inset = Math.min(36, Math.max(16, window.innerWidth * 0.025));
  return Math.max(0, Math.min(window.innerWidth * 0.75, window.innerWidth - inset));
}

function minPreviewWidth(): number {
  return Math.min(window.innerWidth * 0.5, maxPreviewWidth());
}

/**
 * Side panel for previewing a chat attachment. It is non-modal: the conversation stays visible
 * and usable beside it, and the panel doesn't trap focus. Escape closes it, and focus returns to
 * whatever had it before the panel opened.
 */
export default function AttachmentPreviewPanel({
  conversationAttachments = [],
  onAskClaude,
}: AttachmentPreviewPanelProps) {
  const actions = useAppActions();
  const { attachment, dark } = useAppState((state) => ({
    attachment: state.previewAttachment,
    dark: state.dark,
  }));
  const [state, dispatch] = useReducer(panelReducer, INITIAL_PANEL_STATE);
  const [askBusy, setAskBusy] = useState(false);
  const panelRef = useRef<HTMLElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const resizeStart = useRef<{ pointerId: number; x: number; width: number } | null>(null);
  const attachmentId = attachment?.id;
  const isOpen = Boolean(attachment);

  // Load metadata for the open attachment. The reducer ignores results for any other attachment.
  useEffect(() => {
    if (!attachmentId) return;
    dispatch({ type: "open", attachmentId });
    let active = true;
    void api.chat.getAttachment(attachmentId).then(
      (metadata) => {
        if (active) dispatch({ type: "loaded", attachmentId, metadata });
      },
      (cause: unknown) => {
        if (active) {
          dispatch({
            type: "load_failed",
            attachmentId,
            message: cause instanceof Error ? cause.message : "Attachment details could not be loaded.",
          });
        }
      },
    );
    return () => {
      active = false;
    };
  }, [attachmentId]);

  // Remember what had focus, move focus into the panel, and restore it on close
  useEffect(() => {
    if (!isOpen) return;
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    panelRef.current?.focus();
    return () => {
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener?.isConnected) opener.focus();
    };
  }, [isOpen]);

  const metadata = attachment && state.attachmentId === attachment.id ? state.load.metadata : null;
  const current: MessageAttachment | null = metadata ?? attachment;
  const currentId = current?.id;
  const currentName = current?.name;
  const contentUrl = currentId ? api.chat.attachmentContentUrl(currentId) : "";

  const source = useMemo<PreviewSource | null>(
    () =>
      currentId && currentName
        ? { kind: "url", url: contentUrl, name: currentName }
        : null,
    [contentUrl, currentId, currentName],
  );

  // One session per source, so controls and media never carry over between attachments
  const session = useMemo(() => createViewerSession("external"), [source]);

  const context = useMemo<AttachmentPreviewContextValue | null>(
    () => (current ? { attachment: current, askClaude: onAskClaude } : null),
    [current, onAskClaude],
  );

  if (!attachment || !current || !source || !context) return null;

  const isVideo = current.media_type.toLowerCase().startsWith("video/");
  const kind = attachmentKind(current);
  const others = conversationAttachments.filter((item) => item.id !== current.id);
  const compareTarget = state.compareWithId
    ? others.find((item) => item.id === state.compareWithId) ?? null
    : null;

  const onPanelKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    // Inputs use Escape for their own purposes, such as clearing a search box
    if ((event.target as HTMLElement).matches("input, textarea, select, [contenteditable='true']")) return;
    event.stopPropagation();
    actions.closeAttachmentPreview();
  };

  const resizePanel = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.type === "pointerdown") {
      const width = panelRef.current?.getBoundingClientRect().width ?? window.innerWidth * 0.4;
      resizeStart.current = { pointerId: event.pointerId, x: event.clientX, width };
      event.currentTarget.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }
    const start = resizeStart.current;
    if (!start || start.pointerId !== event.pointerId) return;
    if (event.type === "pointermove") {
      const next = start.width + start.x - event.clientX;
      dispatch({ type: "set_width", width: clampWidth(next, minPreviewWidth(), maxPreviewWidth()) });
    } else {
      resizeStart.current = null;
    }
  };

  const resizeWithKeyboard = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const currentWidth =
      state.width ?? panelRef.current?.getBoundingClientRect().width ?? window.innerWidth * 0.4;
    const delta = event.key === "ArrowLeft" ? 24 : -24;
    dispatch({
      type: "set_width",
      width: clampWidth(currentWidth + delta, minPreviewWidth(), maxPreviewWidth()),
    });
  };

  const askAboutFile = async () => {
    if (!onAskClaude || askBusy) return;
    setAskBusy(true);
    let excerpt: string | undefined;
    try {
      if (current.media_type.toLowerCase().startsWith("text/") && current.size <= TEXT_EXCERPT_BYTES) {
        const response = await fetch(contentUrl, { credentials: "same-origin" });
        if (response.ok) excerpt = await response.text();
      }
    } catch {
      // Ask without the excerpt rather than failing the whole request
    }
    try {
      await onAskClaude(buildFileAskPayload({ attachment: current, textExcerpt: excerpt }));
    } catch (cause) {
      actions.showToast(cause instanceof Error ? cause.message : "The attachment could not be added to the composer.");
    } finally {
      setAskBusy(false);
    }
  };

  const panelStyle =
    state.width && !state.fullscreen
      ? { width: `clamp(50vw, ${state.width}px, min(75vw, calc(100vw - var(--attachment-preview-inset))))` }
      : undefined;

  return createPortal(
    <div className="attachment-preview-layer">
      <AttachmentPreviewContext.Provider value={context}>
        <aside
          ref={panelRef}
          role="complementary"
          aria-labelledby="attachment-preview-title"
          tabIndex={-1}
          onKeyDown={onPanelKeyDown}
          className={`attachment-preview-panel${state.fullscreen ? " is-fullscreen" : ""}`}
          style={panelStyle}
        >
          <div
            className="attachment-preview-resize"
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize attachment preview"
            aria-valuemin={Math.round(minPreviewWidth())}
            aria-valuemax={Math.round(maxPreviewWidth())}
            aria-valuenow={Math.round(state.width ?? panelRef.current?.getBoundingClientRect().width ?? window.innerWidth * 0.4)}
            tabIndex={0}
            onPointerDown={resizePanel}
            onPointerMove={resizePanel}
            onPointerUp={resizePanel}
            onPointerCancel={resizePanel}
            onKeyDown={resizeWithKeyboard}
          />

          <header className="attachment-preview-header">
            <div className="attachment-preview-heading">
              <span className="attachment-preview-kind">{kind}</span>
              <h2 id="attachment-preview-title" title={current.name}>{current.name}</h2>
            </div>
            <div className="attachment-preview-header-actions">
              <button
                type="button"
                className="icon-btn"
                aria-label={state.fullscreen ? "Exit full screen preview" : "Show preview full screen"}
                aria-pressed={state.fullscreen}
                title={state.fullscreen ? "Exit full screen" : "Full screen"}
                onClick={() => dispatch({ type: "toggle_fullscreen" })}
              >
                <Icon name={state.fullscreen ? "minimize" : "maximize"} size={18} />
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label="Close attachment preview"
                title="Close preview"
                onClick={actions.closeAttachmentPreview}
              >
                <Icon name="close" size={18} />
              </button>
            </div>
          </header>

          <div className="attachment-preview-meta" aria-label="File details">
            <span>{current.media_type || "Unknown file type"}</span>
            <span>{formatBytes(current.size)}</span>
            <a className="btn s" href={contentUrl} download={current.name}>
              <Icon name="download" size={14} /> Download
            </a>
            <ViewerControlsBar session={session} className="attachment-preview-controls" />
            <div className="attachment-preview-actions">
              {others.length > 0 && !compareTarget && (
                <select
                  className="input"
                  aria-label="Compare with"
                  value=""
                  onChange={(event) => {
                    if (event.target.value) {
                      dispatch({ type: "start_compare", attachmentId: event.target.value });
                    }
                  }}
                >
                  <option value="">Compare with…</option>
                  {others.map((item) => (
                    <option key={item.id} value={item.id}>{item.name}</option>
                  ))}
                </select>
              )}
              {onAskClaude && !isVideo && (
                <button type="button" className="btn s" onClick={() => void askAboutFile()} disabled={askBusy}>
                  {askBusy ? "Preparing…" : "Ask about this"}
                </button>
              )}
            </div>
          </div>

          <div className="attachment-preview-body">
            {state.load.status === "loading" && (
              <div className="attachment-preview-status" role="status">Loading attachment details…</div>
            )}
            {state.load.status === "error" && (
              <div className="attachment-preview-error" role="alert">{state.load.error}</div>
            )}
            {compareTarget ? (
              <CompareView
                left={current}
                right={compareTarget}
                leftUrl={contentUrl}
                rightUrl={api.chat.attachmentContentUrl(compareTarget.id)}
                onClose={() => dispatch({ type: "stop_compare" })}
              />
            ) : (
              <div className="attachment-preview-viewer">
                <PreviewPane
                  source={source}
                  session={session}
                  theme={dark ? "dark" : "light"}
                  defaultPanelOpen={false}
                  showFilename={false}
                  label={`${kind} preview`}
                  companions={COMPANIONS}
                />
              </div>
            )}
          </div>
        </aside>
      </AttachmentPreviewContext.Provider>
    </div>,
    document.body,
  );
}
