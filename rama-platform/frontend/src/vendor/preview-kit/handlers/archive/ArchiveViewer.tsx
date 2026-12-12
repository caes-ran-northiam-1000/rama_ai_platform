import { useEffect, useMemo, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { toError } from "../../utils/assert";
import { formatBytes } from "../../utils/format";
import { toArrayBuffer } from "../../utils/bytes";
import { sourceBlob, sourceName } from "../../utils/source";
import { runInWorker } from "../../workers/runInWorker";
import shared from "../shared/viewer.module.css";
import styles from "./ArchiveViewer.module.css";
import { detectArchiveFormat, type ArchiveFormat } from "./formats";
import { LIMITS } from "./safety";
import { buildTree, type TreeNode } from "./tree";
import type { ArchiveRequest, ArchiveResult, ExtractResult, ListResult } from "./types";

const MAX_BYTES = 500 * 1024 * 1024;

interface OpenArchive {
  format: ArchiveFormat;
  buffer: ArrayBuffer;
}

export default function ArchiveViewer({ source, onError, onReady }: ViewerProps) {
  const [open, setOpen] = useState<OpenArchive | null>(null);
  const [listing, setListing] = useState<ListResult | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    setOpen(null);
    setListing(null);
    setSelected(new Set());

    (async () => {
      try {
        const bytes = await sourceBlob(source).arrayBuffer();
        if (bytes.byteLength > MAX_BYTES) {
          throw new Error("This archive is larger than 500 MB.");
        }
        const format = detectArchiveFormat(bytes, sourceName(source));
        if (!format) throw new Error("Unsupported archive format.");

        // Keep a copy for later extraction. The transfer below detaches the original.
        const copy = bytes.slice(0);
        const result = await runInWorker<ArchiveRequest, ArchiveResult>(
          workerFactory,
          { type: "list", format, buffer: bytes },
          [bytes],
          controller.signal,
        );
        if (cancelled) return;
        setOpen({ format, buffer: copy });
        setListing(result as ListResult);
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

  const tree = useMemo(() => (listing ? buildTree(listing.entries) : null), [listing]);

  if (!listing || !tree || !open) return <p className={shared.notice}>Reading archive…</p>;

  function toggle(path: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  async function extract(paths: string[]) {
    if (!open || paths.length === 0) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await runInWorker<ArchiveRequest, ArchiveResult>(
        workerFactory,
        { type: "extract", format: open.format, buffer: open.buffer.slice(0), paths },
        [],
      );
      const files = (result as ExtractResult).files;
      if (files.length === 0) {
        setNotice("Nothing to extract from that selection.");
        return;
      }
      if (files.length === 1 && files[0]) {
        saveBytes(files[0].bytes, baseName(files[0].path));
      } else {
        await saveZip(files);
      }
      setNotice(`Extracted ${files.length} ${files.length === 1 ? "file" : "files"}.`);
    } catch (e) {
      setNotice(`Extraction failed: ${toError(e).message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={shared.root}>
      <div className={shared.toolbar}>
        <span className={shared.muted}>
          {open.format.toUpperCase()} · {listing.entries.length.toLocaleString()} entries
        </span>
        <span className={shared.spacer} />
        <button
          type="button"
          className={shared.button}
          disabled={selected.size === 0 || busy}
          onClick={() => extract([...selected])}
        >
          Extract selected
        </button>
        <button
          type="button"
          className={shared.button}
          disabled={busy}
          onClick={() => extract(tree.children.map((c) => c.path))}
        >
          Extract all
        </button>
      </div>

      {listing.truncated && (
        <p className={shared.notice} role="status">
          Showing the first {LIMITS.maxEntries.toLocaleString()} entries of this archive.
        </p>
      )}
      {notice && (
        <p className={shared.notice} role="status">
          {notice}
        </p>
      )}

      <div className={shared.scroll}>
        <ul className={styles.tree} aria-label="Archive contents">
          {tree.children.map((node) => (
            <NodeRow key={node.path} node={node} selected={selected} onToggle={toggle} />
          ))}
        </ul>

        {listing.rejected.length > 0 && (
          <div>
            <p className={styles.reject}>
              {listing.rejected.length} entries were skipped for safety reasons:
            </p>
            <ul className={styles.reject}>
              {listing.rejected.slice(0, 50).map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

interface NodeRowProps {
  node: TreeNode;
  selected: Set<string>;
  onToggle: (path: string) => void;
}

function NodeRow({ node, selected, onToggle }: NodeRowProps) {
  const [expanded, setExpanded] = useState(false);
  const checked = selected.has(node.path);

  return (
    <li>
      <div className={styles.row}>
        <input
          type="checkbox"
          className={styles.check}
          aria-label={`Select ${node.path}`}
          checked={checked}
          onChange={() => onToggle(node.path)}
        />
        {node.isDirectory ? (
          <button
            type="button"
            className={`${styles.toggle} ${styles.name}`}
            aria-expanded={expanded}
            onClick={() => setExpanded((o) => !o)}
          >
            <span aria-hidden="true">{expanded ? "▾ " : "▸ "}</span>
            {node.name}/
          </button>
        ) : (
          <span className={styles.name}>{node.name}</span>
        )}
        {!node.isDirectory && <span className={styles.size}>{formatBytes(node.size)}</span>}
      </div>
      {node.isDirectory && expanded && (
        <ul className={styles.list} role="group">
          {node.children.map((child) => (
            <NodeRow key={child.path} node={child} selected={selected} onToggle={onToggle} />
          ))}
        </ul>
      )}
    </li>
  );
}

function workerFactory(): Worker {
  return new Worker(new URL("./archive.worker.ts", import.meta.url), { type: "module" });
}

function baseName(path: string): string {
  return path.slice(path.lastIndexOf("/") + 1) || "file";
}

function saveBytes(bytes: Uint8Array, name: string) {
  const url = URL.createObjectURL(new Blob([toArrayBuffer(bytes)]));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Packs several extracted files into one ZIP for download, whatever the source format was. */
async function saveZip(files: { path: string; bytes: Uint8Array }[]) {
  const { zipSync } = await import("fflate");
  const input: Record<string, Uint8Array> = {};
  for (const file of files) input[file.path] = file.bytes;
  saveBytes(zipSync(input), "extracted.zip");
}
