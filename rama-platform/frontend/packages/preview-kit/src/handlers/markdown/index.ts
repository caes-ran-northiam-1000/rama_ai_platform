import type { PreviewHandler } from "../../types/handler";

export const markdownHandler: PreviewHandler = {
  id: "markdown",
  label: "Markdown",
  category: "document",
  extensions: ["md", "markdown"],
  mimeTypes: ["text/markdown"],
  priority: 20,
  load: () => import("./MarkdownViewer"),
};
