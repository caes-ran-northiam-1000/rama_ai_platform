export interface RtfRequest {
  buffer: ArrayBuffer;
}

export interface RtfResult {
  /** Unsanitized HTML. The main thread sanitizes it, since DOMPurify needs a DOM. */
  html: string;
}
