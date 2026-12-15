import type { PreviewHandler } from "../../types/handler";

export const pptxHandler: PreviewHandler = {
  id: "pptx",
  label: "Presentation",
  category: "document",
  extensions: ["pptx"],
  mimeTypes: ["application/vnd.openxmlformats-officedocument.presentationml.presentation"],
  priority: 40,
  load: () => import("./PptxViewer"),
};
