import mammoth from "mammoth";
import { defineWorker } from "../../workers/shared";
import type { DocxRequest, DocxResult } from "./types";

defineWorker<DocxRequest, DocxResult>(async ({ buffer }) => {
  // mammoth escapes text and embeds images as data URIs. It never runs macros or scripts.
  const result = await mammoth.convertToHtml({ arrayBuffer: buffer });
  return {
    html: result.value,
    warnings: result.messages.map((m) => m.message),
  };
});
