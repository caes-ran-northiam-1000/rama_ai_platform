import type { PreviewHandler } from "../../types/handler";

export const htmlHandler: PreviewHandler = {
  id: "html",
  label: "HTML",
  category: "document",
  extensions: ["html", "htm"],
  mimeTypes: ["text/html"],
  priority: 25,
  load: () => import("./HtmlViewer"),
};
