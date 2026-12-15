import type { StructuredFormat } from "./parse";

export interface StructuredRequest {
  text: string;
  format: StructuredFormat;
}

export interface StructuredResult {
  value: unknown;
}
