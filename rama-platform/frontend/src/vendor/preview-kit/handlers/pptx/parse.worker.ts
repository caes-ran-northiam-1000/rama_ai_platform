import { unzipSync } from "fflate";
import { defineWorker } from "../../workers/shared";
import { parseDeck } from "./parse";
import type { DeckModel, PptxRequest } from "./types";

/** Declared sizes above this are skipped before decompression, which guards against zip bombs. */
const MAX_PART_BYTES = 25 * 1024 * 1024;

defineWorker<PptxRequest, DeckModel>(({ buffer }) => {
  const files = unzipSync(new Uint8Array(buffer), {
    filter: (file) => isNeededPart(file.name) && file.originalSize <= MAX_PART_BYTES,
  });
  return parseDeck(files);
});

function isNeededPart(name: string): boolean {
  return (
    name === "ppt/presentation.xml" ||
    name === "ppt/_rels/presentation.xml.rels" ||
    name.startsWith("ppt/slides/") ||
    name.startsWith("ppt/media/")
  );
}
