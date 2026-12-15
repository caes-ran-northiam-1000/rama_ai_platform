import * as XLSX from "xlsx";
import { defineWorker } from "../../workers/shared";
import type { Cell, SheetData, XlsxRequest, XlsxResult } from "./types";

/** Limits keep memory and the DOM bounded. Rows past these are dropped, with a notice shown. */
const MAX_ROWS = 5000;
const MAX_COLS = 100;

defineWorker<XlsxRequest, XlsxResult>(({ buffer }) => {
  // Reads cached formula results, not recalculated ones. Dates come through as Date objects.
  const workbook = XLSX.read(buffer, { type: "array", cellDates: true });

  const sheets: SheetData[] = workbook.SheetNames.map((name) => {
    const ws = workbook.Sheets[name];
    if (!ws) return { name, rows: [], truncated: false };

    const raw = XLSX.utils.sheet_to_json<unknown[]>(ws, {
      header: 1,
      defval: null,
      blankrows: false,
    });

    return {
      name,
      rows: raw.slice(0, MAX_ROWS).map((row) => row.slice(0, MAX_COLS).map(normalizeCell)),
      truncated: raw.length > MAX_ROWS,
    };
  });

  return { sheets };
});

/** Converts SheetJS values to plain, structured-clone-safe primitives. */
function normalizeCell(value: unknown): Cell {
  if (value === null || value === undefined) return null;
  if (value instanceof Date) return value.toISOString();
  if (typeof value === "number" || typeof value === "string" || typeof value === "boolean") {
    return value;
  }
  return String(value);
}
