import type { PreviewHandler } from "../../types/handler";

export const archiveHandler: PreviewHandler = {
  id: "archive",
  label: "Archive",
  category: "archive",
  extensions: ["zip", "rar", "7z"],
  mimeTypes: [
    "application/zip",
    "application/x-zip-compressed",
    "application/vnd.rar",
    "application/x-rar-compressed",
    "application/x-7z-compressed",
  ],
  priority: 30,
  load: () => import("./ArchiveViewer"),
};
