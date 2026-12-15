import type { PreviewHandler } from "../../types/handler";
import { matchesAt } from "../../detect/signatures";

const PDF_MAGIC = [0x25, 0x50, 0x44, 0x46]; // "%PDF"

export const pdfHandler: PreviewHandler = {
  id: "pdf",
  label: "PDF",
  category: "document",
  extensions: ["pdf"],
  mimeTypes: ["application/pdf"],
  detect: (head) => matchesAt(head, PDF_MAGIC, 0),
  signatureBytes: 4,
  priority: 40,
  load: () => import("./PdfViewer"),
};
