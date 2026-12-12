import type { PreviewHandler } from "../../types/handler";

export const textHandler: PreviewHandler = {
  id: "text",
  label: "Text and code",
  category: "text",
  extensions: [
    "txt", "log", "csv", "tsv", "ini", "conf", "env", "diff", "patch", "xml",
    "ts", "tsx", "js", "jsx", "mjs", "cjs", "py", "rb", "go", "rs", "java", "kt",
    "swift", "c", "h", "cc", "cpp", "hpp", "cs", "php", "sh", "bash", "zsh",
    "ps1", "sql", "css", "scss", "less",
  ],
  mimeTypes: ["text/plain"],
  priority: 10,
  load: () => import("./TextViewer"),
};
