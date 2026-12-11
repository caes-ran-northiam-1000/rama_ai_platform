import { serializeDeck, type EmbeddedAsset } from '../../core/schema';
import type { Deck, Id } from '../../core/types';
import { blobToDataUrl } from '../blobs';
import { exportFilename, throwIfAborted, type ExportAdapter, type ExportContext } from './ExportAdapter';

export interface JsonExportOptions {
  pretty?: boolean;
  /** Embed image blobs as data URLs so the file is self-contained. Default true. */
  embedAssets?: boolean;
}

export async function serializeDeckWithAssets(
  deck: Deck,
  getAssetBlob: (id: Id) => Promise<Blob | null>,
  opts: JsonExportOptions & { signal?: AbortSignal } = {},
): Promise<string> {
  const embeddedAssets: Record<Id, EmbeddedAsset> = {};
  if (opts.embedAssets !== false) {
    for (const id of Object.keys(deck.assets)) {
      throwIfAborted(opts.signal);
      const blob = await getAssetBlob(id);
      if (blob) embeddedAssets[id] = { mime: blob.type || deck.assets[id]!.mime, dataUrl: await blobToDataUrl(blob) };
    }
  }
  return serializeDeck(deck, { pretty: opts.pretty, embeddedAssets });
}

export const jsonExporter: ExportAdapter<JsonExportOptions> = {
  id: 'json',
  label: 'Deck file (.deck)',
  extension: 'deck',
  mime: 'application/json',
  description: 'Editable, lossless copy of the whole presentation including images.',
  async export(ctx: ExportContext, options = {}) {
    const text = await serializeDeckWithAssets(ctx.deck, ctx.getAssetBlob, { ...options, signal: ctx.signal });
    ctx.onProgress?.(1, 1);
    return {
      blob: new Blob([text], { type: 'application/json' }),
      filename: exportFilename(ctx.deck, 'deck'),
      mime: 'application/json',
      warnings: [],
    };
  },
};
