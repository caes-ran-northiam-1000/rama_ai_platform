import { downloadBlob } from '../blobs';
import {
  type ExportAdapter,
  type ExportContext,
  type ExportResult,
} from './ExportAdapter';
import { jsonExporter } from './json';
import { pdfExporter } from './pdf';
import { pngExporter } from './png';
import { pptxExporter } from './pptx';

export * from './ExportAdapter';
export { jsonExporter, serializeDeckWithAssets } from './json';
export type { JsonExportOptions } from './json';
export { pngExporter, createThumbnail } from './png';
export type { PngExportOptions } from './png';
export { pdfExporter } from './pdf';
export type { PdfExportOptions } from './pdf';
export { pptxExporter } from './pptx';
export type { PptxExportOptions } from './pptx';
export { createZip, crc32 } from './zip';

const registry = new Map<string, ExportAdapter>();

export function registerExporter(adapter: ExportAdapter<never> | ExportAdapter): void {
  registry.set(adapter.id, adapter as unknown as ExportAdapter);
}
export const getExporter = (id: string): ExportAdapter | undefined => registry.get(id);
export const listExporters = (): ExportAdapter[] => [...registry.values()];

[jsonExporter, pptxExporter, pdfExporter, pngExporter].forEach(registerExporter);

export async function runExport(id: string, ctx: ExportContext, options?: object): Promise<ExportResult> {
  const adapter = registry.get(id);
  if (!adapter) throw new Error(`Unknown export format "${id}".`);
  return adapter.export(ctx, options);
}

export const downloadExport = (result: ExportResult): void => downloadBlob(result.blob, result.filename);
