import { createContext, useContext } from "react";
import type { MessageAttachment } from "../../../types";
import type { AskPayload } from "../askClaude/buildAskPayload";

export interface AttachmentPreviewContextValue {
  attachment: MessageAttachment;
  /** Sends a prepared payload to the composer. Undefined when the host doesn't support it. */
  askClaude?: (payload: AskPayload) => void | Promise<void>;
}

/**
 * Lets companion components (such as the video reviewer) reach the attachment and the
 * "ask Claude" action without the preview kit knowing about either.
 */
export const AttachmentPreviewContext = createContext<AttachmentPreviewContextValue | null>(null);

export function useAttachmentPreview(): AttachmentPreviewContextValue {
  const value = useContext(AttachmentPreviewContext);
  if (!value) throw new Error("useAttachmentPreview must be used inside the attachment preview panel");
  return value;
}
