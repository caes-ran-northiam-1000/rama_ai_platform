import type { ComponentType } from "react";
import type { CompanionProps } from "preview-kit";
import { VideoReviewer } from "../video/VideoReviewer";
import { ImageReviewer } from "../image/ImageReviewer";

/**
 * Companion components keyed by preview handler id. The library renders the matching one
 * beside the viewer, so adding a format means adding an entry here and nothing in the panel.
 */
export const COMPANIONS: Readonly<Record<string, ComponentType<CompanionProps>>> = {
  image: ImageReviewer,
  video: VideoReviewer,
};
