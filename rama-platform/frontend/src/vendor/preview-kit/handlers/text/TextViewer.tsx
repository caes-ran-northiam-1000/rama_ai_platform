import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { extensionOf } from "../../detect";
import { toError } from "../../utils/assert";
import { sourceName } from "../../utils/source";
import { readSourceText } from "../shared/readSource";
import { highlight, languageFor } from "./shiki";
import shared from "../shared/viewer.module.css";

const MAX_BYTES = 2 * 1024 * 1024;
/** Above this length, skip highlighting so large files stay responsive. */
const HIGHLIGHT_LIMIT = 300_000;

interface Loaded {
  text: string;
  html: string | null;
  truncated: boolean;
}

export default function TextViewer({ source, theme, onError, onReady }: ViewerProps) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [copied, setCopied] = useState(false);
  const lang = languageFor(extensionOf(sourceName(source)));

  useEffect(() => {
    let cancelled = false;
    setLoaded(null);

    (async () => {
      try {
        const { text, truncated } = await readSourceText(source, MAX_BYTES);
        const html = text.length > HIGHLIGHT_LIMIT ? null : await highlight(text, lang, theme);
        if (cancelled) return;
        setLoaded({ text, html, truncated });
        onReady?.();
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [source, lang, theme]);

  if (!loaded) return <p className={shared.notice}>Loading…</p>;

  async function copy() {
    if (!loaded) return;
    try {
      await navigator.clipboard.writeText(loaded.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard access denied: leave the button unchanged
    }
  }

  const lineCount = loaded.text.split("\n").length;

  return (
    <div className={shared.root}>
      <div className={shared.toolbar}>
        <span className={shared.muted}>{lineCount.toLocaleString()} lines</span>
        <span className={shared.spacer} />
        <button type="button" className={shared.button} onClick={copy}>
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      {loaded.truncated && (
        <p className={shared.notice} role="status">
          Showing the first 2 MB of this file.
        </p>
      )}
      <div className={shared.scroll}>
        {loaded.html ? (
          <div className={shared.code} dangerouslySetInnerHTML={{ __html: loaded.html }} />
        ) : (
          <pre className={shared.plain}>{loaded.text}</pre>
        )}
      </div>
    </div>
  );
}
