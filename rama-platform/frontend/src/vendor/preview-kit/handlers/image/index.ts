import type { PreviewHandler } from "../../types/handler";

export const imageHandler: PreviewHandler = {
  id: "image",
  label: "Image",
  category: "image",
  extensions: ["png", "jpg", "jpeg", "gif", "svg", "webp", "bmp", "ico", "avif"],
  mimeTypes: ["image/png", "image/jpeg", "image/gif", "image/svg+xml", "image/webp", "image/bmp", "image/x-icon", "image/avif"],
  priority: 30,
  load: () => import("./ImageViewer"),
};
