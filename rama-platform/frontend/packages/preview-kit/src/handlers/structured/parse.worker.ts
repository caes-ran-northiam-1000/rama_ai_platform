import { defineWorker } from "../../workers/shared";
import { parseStructured } from "./parse";
import type { StructuredRequest, StructuredResult } from "./types";

defineWorker<StructuredRequest, StructuredResult>(({ text, format }) => ({
  value: parseStructured(text, format),
}));
