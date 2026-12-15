import type { PreviewHandler } from "../../types/handler";

export const audioHandler: PreviewHandler = {
  id: "audio",
  label: "Audio",
  category: "audio",
  extensions: ["mp3", "wav", "ogg", "oga", "flac", "aac", "m4a", "opus"],
  mimeTypes: ["audio/mpeg", "audio/wav", "audio/ogg", "audio/flac", "audio/aac", "audio/mp4", "audio/opus"],
  priority: 30,
  load: () => import("./AudioPlayer"),
};
