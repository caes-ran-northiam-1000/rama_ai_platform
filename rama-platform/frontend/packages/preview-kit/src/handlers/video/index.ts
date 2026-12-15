import type { PreviewHandler } from "../../types/handler";

export const videoHandler: PreviewHandler = {
  id: "video",
  label: "Video",
  category: "video",
  extensions: ["mp4", "webm", "mov", "m4v", "avi", "mkv"],
  mimeTypes: ["video/mp4", "video/webm", "video/quicktime", "video/x-msvideo", "video/x-matroska"],
  priority: 30,
  load: () => import("./VideoPlayer"),
};
