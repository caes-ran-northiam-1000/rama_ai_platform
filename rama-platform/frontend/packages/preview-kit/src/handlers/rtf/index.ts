import type { PreviewHandler } from "../../types/handler";

export const rtfHandler: PreviewHandler = {
  id: "rtf",
  label: "Rich text",
  category: "document",
  extensions: ["rtf"],
  mimeTypes: ["application/rtf", "text/rtf"],
  priority: 40,
  load: () => import("./RtfViewer"),
};
