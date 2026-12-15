import type { PreviewHandler } from "../../types/handler";

export const xlsxHandler: PreviewHandler = {
  id: "xlsx",
  label: "Spreadsheet",
  category: "data",
  extensions: ["xlsx", "xlsm"],
  mimeTypes: ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
  priority: 40,
  load: () => import("./XlsxViewer"),
};
