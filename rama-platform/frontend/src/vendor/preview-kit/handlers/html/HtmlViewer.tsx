import { useEffect, useMemo, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import type { ResolvedTheme } from "../../core/theme/ThemeProvider";
import { toError } from "../../utils/assert";
import { sourceName } from "../../utils/source";
import { readSourceText } from "../shared/readSource";
import { sanitizeHtml } from "../shared/sanitize";
import shared from "../shared/viewer.module.css";
import styles from "./HtmlViewer.module.css";

const MAX_BYTES = 5 * 1024 * 1024;

interface Loaded {
  html: string;
  truncated: boolean;
}

export default function HtmlViewer({ source, theme, onError, onReady }: ViewerProps) {
  const name = sourceName(source);
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoaded(null);

    (async () => {
      try {
        const { text, truncated } = await readSourceText(source, MAX_BYTES);
        if (cancelled) return;
        setLoaded({ html: sanitizeHtml(text, { keepStyles: true }), truncated });
        onReady?.();
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [source]);

  const srcDoc = useMemo(
    () => (loaded ? buildDocument(loaded.html, theme) : null),
    [loaded, theme],
  );

  if (srcDoc === null) return <p className={shared.notice}>Loading…</p>;

  return (
    <div className={shared.root}>
      {loaded?.truncated && (
        <p className={shared.notice} role="status">
          Showing the first 5 MB of this file.
        </p>
      )}
      <iframe
        className={styles.frame}
        title={name}
        sandbox="allow-popups allow-popups-to-escape-sandbox"
        srcDoc={srcDoc}
      />
    </div>
  );
}

/**
 * Wraps sanitized HTML in a document with a strict CSP. `default-src 'none'` blocks
 * every network request, so only inline data-URI images and styles can load.
 */
function buildDocument(html: string, theme: ResolvedTheme): string {
  const colors =
    theme === "dark"
      ? { bg: "#121214", fg: "#ececf1", link: "#8ab4f8" }
      : { bg: "#ffffff", fg: "#1a1a1a", link: "#1a73e8" };

  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:">
<style>
body { margin: 16px; background: ${colors.bg}; color: ${colors.fg}; font: 15px/1.6 system-ui, sans-serif; overflow-wrap: anywhere; }
a { color: ${colors.link}; }
img { max-width: 100%; height: auto; }
table { border-collapse: collapse; }
td, th { padding: 4px 6px; }
</style>
</head>
<body>${html}</body>
</html>`;
}
