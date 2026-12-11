import type { Deck, Id, Slide } from '../../core/types';
import { sanitizeFilename } from '../blobs';
import type { SlidesStorage } from '../storage/StorageAdapter';

export interface ExportContext {
  deck: Deck;
  getAssetBlob: (id: Id) => Promise<Blob | null>;
  /** Export only these slides (in deck order). Default: all. */
  slideIds?: readonly Id[];
  /** Include slides hidden from the slideshow. Each exporter has its own default. */
  includeHidden?: boolean;
  onProgress?: (done: number, total: number, label?: string) => void;
  signal?: AbortSignal;
}

export interface ExportResult {
  blob: Blob;
  filename: string;
  mime: string;
  /** Things that couldn't be represented faithfully (gradients, animations...). */
  warnings: string[];
}

export interface ExportAdapter<O extends object = object> {
  id: string;
  label: string;
  extension: string;
  mime: string;
  description: string;
  export(ctx: ExportContext, options?: O): Promise<ExportResult>;
}

export class ExportAbortedError extends Error {
  constructor() {
    super('Export cancelled.');
    this.name = 'ExportAbortedError';
  }
}

export function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new ExportAbortedError();
}

export function selectSlides(ctx: ExportContext, defaultIncludeHidden: boolean): Slide[] {
  const include = ctx.includeHidden ?? defaultIncludeHidden;
  const ids = ctx.slideIds ? new Set(ctx.slideIds) : null;
  return ctx.deck.slides.filter((s) => {
    if (ids) return ids.has(s.id);
    return include || !s.hidden;
  });
}

export const exportFilename = (deck: Deck, extension: string, suffix = ''): string =>
  `${sanitizeFilename(deck.title)}${suffix}.${extension}`;

export function createExportContext(
  deck: Deck,
  storage: Pick<SlidesStorage, 'getAssetBlob'>,
  extra: Partial<Omit<ExportContext, 'deck' | 'getAssetBlob'>> = {},
): ExportContext {
  return { deck, getAssetBlob: (id) => storage.getAssetBlob(id), ...extra };
}
