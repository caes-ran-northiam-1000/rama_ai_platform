import { defineWorker } from "../../workers/shared";
import { extractZipSafely, listZip } from "./zipLimits";
import type { ArchiveRequest, ArchiveResult } from "./types";

defineWorker<ArchiveRequest, ArchiveResult>(async (request) => {
  if (request.format === "zip") {
    const zip = new Uint8Array(request.buffer);
    return request.type === "list" ? listZip(zip) : extractZipSafely(zip, request.paths);
  }

  // RAR and 7Z: the WebAssembly reader is fetched only when one of these is opened
  const reader = await import("./wasm/libarchive");
  return request.type === "list"
    ? reader.listWithLibarchive(request.buffer)
    : reader.extractWithLibarchive(request.buffer, request.paths);
});
