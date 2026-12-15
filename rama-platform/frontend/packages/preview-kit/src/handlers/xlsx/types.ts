export type Cell = string | number | boolean | null;

export interface SheetData {
  name: string;
  rows: Cell[][];
  /** True when the sheet had more rows than the worker keeps. */
  truncated: boolean;
}

export interface XlsxRequest {
  buffer: ArrayBuffer;
}

export interface XlsxResult {
  sheets: SheetData[];
}
