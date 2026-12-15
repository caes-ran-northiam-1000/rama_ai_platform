import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { toError } from "../../utils/assert";
import { sourceBlob } from "../../utils/source";
import { runInWorker } from "../../workers/runInWorker";
import shared from "../shared/viewer.module.css";
import styles from "./XlsxViewer.module.css";
import type { Cell, SheetData, XlsxRequest, XlsxResult } from "./types";

const MAX_BYTES = 25 * 1024 * 1024;
const PAGE_ROWS = 500;

export default function XlsxViewer({ source, onError, onReady }: ViewerProps) {
  const [sheets, setSheets] = useState<SheetData[] | null>(null);
  const [active, setActive] = useState(0);
  const [shown, setShown] = useState(PAGE_ROWS);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    setSheets(null);

    (async () => {
      try {
        const buffer = await sourceBlob(source).arrayBuffer();
        if (buffer.byteLength > MAX_BYTES) {
          throw new Error("This workbook is larger than 25 MB.");
        }
        const result = await runInWorker<XlsxRequest, XlsxResult>(
          () => new Worker(new URL("./parse.worker.ts", import.meta.url), { type: "module" }),
          { buffer },
          [buffer],
          controller.signal,
        );
        if (cancelled) return;
        setSheets(result.sheets);
        onReady?.();
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [source]);

  if (!sheets) return <p className={shared.notice}>Loading spreadsheet…</p>;
  if (sheets.length === 0) return <p className={shared.notice}>This workbook has no sheets.</p>;

  const sheet = sheets[active] ?? sheets[0];
  if (!sheet) return null;

  const visible = sheet.rows.slice(0, shown);
  const [header, ...body] = visible;
  const columns = sheet.rows.reduce((max, row) => Math.max(max, row.length), 0);

  return (
    <div className={shared.root}>
      <div className={styles.tabs} role="tablist" aria-label="Sheets">
        {sheets.map((s, i) => (
          <button
            key={`${i}-${s.name}`}
            type="button"
            role="tab"
            aria-selected={i === active}
            className={`${styles.tab} ${i === active ? styles.tabActive : ""}`}
            onClick={() => {
              setActive(i);
              setShown(PAGE_ROWS);
            }}
          >
            {s.name}
          </button>
        ))}
      </div>

      {sheet.truncated && (
        <p className={shared.notice} role="status">
          Showing the first 5,000 rows of this sheet.
        </p>
      )}

      <div className={styles.wrap}>
        {!header ? (
          <p className={shared.notice}>This sheet is empty.</p>
        ) : (
          <table className={styles.table}>
            <thead className={styles.header}>
              <tr>
                {Array.from({ length: columns }, (_, c) => (
                  <th key={c} scope="col">
                    {displayCell(header[c])}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.map((row, r) => (
                <tr key={r}>
                  {Array.from({ length: columns }, (_, c) => {
                    const value = row[c];
                    return (
                      <td key={c} className={typeof value === "number" ? styles.num : undefined}>
                        {displayCell(value)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {sheet.rows.length > shown && (
        <div className={shared.toolbar}>
          <span className={shared.muted}>
            Showing {shown.toLocaleString()} of {sheet.rows.length.toLocaleString()} rows
          </span>
          <span className={shared.spacer} />
          <button type="button" className={shared.button} onClick={() => setShown((n) => n + PAGE_ROWS)}>
            Show more
          </button>
        </div>
      )}
    </div>
  );
}

function displayCell(value: Cell | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}
