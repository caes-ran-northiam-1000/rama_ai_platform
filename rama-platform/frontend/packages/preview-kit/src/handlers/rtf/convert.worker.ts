import { defineWorker } from "../../workers/shared";
import { rtfToHtml } from "./convert";
import type { RtfRequest, RtfResult } from "./types";

defineWorker<RtfRequest, RtfResult>(({ buffer }) => {
  // RTF is 7-bit with hex escapes for the rest, so windows-1252 covers the bytes in practice
  const text = new TextDecoder("windows-1252").decode(buffer);
  if (!text.trimStart().startsWith("{\\rtf")) {
    throw new Error("This file doesn't look like an RTF document.");
  }
  return { html: rtfToHtml(text) };
});
