import type { PreviewHandler } from "../../types/handler";

export const docxHandler: PreviewHandler = {
  id: "docx",
  label: "Word document",
  category: "document",
  extensions: ["docx"],
  mimeTypes: ["application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
  priority: 40,
  load: () => import("./DocxViewer"),
};
