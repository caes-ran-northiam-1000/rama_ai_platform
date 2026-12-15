import type { PreviewHandler } from "../../types/handler";

export const structuredHandler: PreviewHandler = {
  id: "structured",
  label: "JSON, YAML, TOML",
  category: "data",
  extensions: ["json", "yaml", "yml", "toml"],
  mimeTypes: ["application/json", "application/yaml", "application/toml"],
  priority: 20,
  load: () => import("./StructuredViewer"),
};
