import type { ComponentType } from "react";
import type { PreviewHandler, ViewerProps } from "../types/handler";
import { mergeHandlers } from "./plugins";
import { textHandler } from "../handlers/text";
import { markdownHandler } from "../handlers/markdown";
import { structuredHandler } from "../handlers/structured";
import { imageHandler } from "../handlers/image";
import { audioHandler } from "../handlers/audio";
import { videoHandler } from "../handlers/video";
import { pdfHandler } from "../handlers/pdf";
import { docxHandler } from "../handlers/docx";
import { xlsxHandler } from "../handlers/xlsx";
import { rtfHandler } from "../handlers/rtf";
import { htmlHandler } from "../handlers/html";
import { pptxHandler } from "../handlers/pptx";
import { archiveHandler } from "../handlers/archive";
import { model3dHandler } from "../handlers/model3d";

/**
 * Built-in handlers. Each descriptor is small; its viewer loads only when a file of that type opens.
 * Includes text, media, document, archive, and 3D viewers; each viewer remains lazy-loaded.
 */
export const BUILTIN_HANDLERS: readonly PreviewHandler[] = [
  textHandler,
  markdownHandler,
  structuredHandler,
  imageHandler,
  audioHandler,
  videoHandler,
  pdfHandler,
  docxHandler,
  xlsxHandler,
  rtfHandler,
  htmlHandler,
  pptxHandler,
  archiveHandler,
  model3dHandler,
];

export type ViewerComponent = ComponentType<ViewerProps>;

export interface Registry {
  /** Merged, validated, priority-sorted handler list. Pass this to detectFileType. */
  readonly handlers: readonly PreviewHandler[];
  getHandler(id: string): PreviewHandler | undefined;
  /**
   * Loads a handler's viewer component. The import runs once per handler and
   * the result is cached. A failed load is not cached, so a retry can succeed.
   */
  loadViewer(handler: PreviewHandler): Promise<ViewerComponent>;
}

/**
 * Creates a registry for one set of plugins. PreviewPane builds one per
 * distinct `plugins` array (memoized), so the viewer cache is shared
 * across files and across re-renders.
 */
export function createRegistry(plugins: readonly PreviewHandler[] = []): Registry {
  const handlers = mergeHandlers(BUILTIN_HANDLERS, plugins);
  const byId = new Map<string, PreviewHandler>(handlers.map((h) => [h.id, h]));
  const viewers = new WeakMap<PreviewHandler, Promise<ViewerComponent>>();

  return {
    handlers,

    getHandler(id) {
      return byId.get(id);
    },

    loadViewer(handler) {
      const cached = viewers.get(handler);
      if (cached) return cached;

      // Wrapping in Promise.resolve turns a synchronous throw from load() into a rejection
      const pending = Promise.resolve()
        .then(() => handler.load())
        .then((mod) => {
          if (mod?.default == null) {
            throw new Error(`Preview handler "${handler.id}" did not export a default component`);
          }
          return mod.default;
        });

      // Drop failed loads from the cache so a later attempt can retry
      pending.catch(() => {
        viewers.delete(handler);
      });
      viewers.set(handler, pending);
      return pending;
    },
  };
}
