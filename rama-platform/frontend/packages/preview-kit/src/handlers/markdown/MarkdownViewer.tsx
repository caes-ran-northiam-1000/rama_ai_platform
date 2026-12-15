import { useEffect, useMemo, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ViewerProps } from "../../types/handler";
import type { ResolvedTheme } from "../../core/theme/ThemeProvider";
import { toError } from "../../utils/assert";
import { readSourceText } from "../shared/readSource";
import { highlight } from "../text/shiki";
import shared from "../shared/viewer.module.css";
import styles from "./MarkdownViewer.module.css";

const MAX_BYTES = 2 * 1024 * 1024;

export default function MarkdownViewer({ source, theme, onError, onReady }: ViewerProps) {
  const [content, setContent] = useState<{ text: string; truncated: boolean } | null>(null);
  const components = useMemo(() => buildComponents(theme), [theme]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const result = await readSourceText(source, MAX_BYTES);
        if (cancelled) return;
        setContent(result);
        onReady?.();
      } catch (e) {
        if (!cancelled) onError(toError(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [source]);

  if (!content) return <p className={shared.notice}>Loading…</p>;

  return (
    <div className={shared.root}>
      {content.truncated && (
        <p className={shared.notice} role="status">
          Showing the first 2 MB of this file.
        </p>
      )}
      <div className={shared.scroll}>
        <article className={styles.prose}>
          <Markdown remarkPlugins={[remarkGfm]} components={components}>
            {content.text}
          </Markdown>
        </article>
      </div>
    </div>
  );
}

/**
 * react-markdown does not render raw HTML and strips javascript: URLs by default.
 * The overrides below add two more protections:
 * - Links open in a new tab without access to the opener.
 * - Remote images are not loaded, because that would send a request from the reader's browser.
 */
function buildComponents(theme: ResolvedTheme): Components {
  return {
    a({ href, children }) {
      return (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {children}
        </a>
      );
    },
    img({ src, alt }) {
      const allowed = typeof src === "string" && src.startsWith("data:");
      if (!allowed) {
        return <span className={styles.imgBlocked}>[image blocked: {alt || "no description"}]</span>;
      }
      return <img className={styles.img} src={src} alt={alt ?? ""} />;
    },
    code({ className, children }) {
      const match = /language-([\w+-]+)/.exec(className ?? "");
      if (!match) {
        return <code className={styles.inline}>{children}</code>;
      }
      return (
        <CodeBlock
          code={String(children).replace(/\n$/, "")}
          lang={match[1] ?? "text"}
          theme={theme}
        />
      );
    },
  };
}

function CodeBlock({ code, lang, theme }: { code: string; lang: string; theme: ResolvedTheme }) {
  const [html, setHtml] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    highlight(code, lang, theme)
      .then((result) => {
        if (!cancelled) setHtml(result);
      })
      .catch(() => {
        // Keep the plain fallback block
      });
    return () => {
      cancelled = true;
    };
  }, [code, lang, theme]);

  if (html === null) {
    return (
      <pre className={styles.code}>
        <code>{code}</code>
      </pre>
    );
  }
  return <div className={styles.code} dangerouslySetInnerHTML={{ __html: html }} />;
}
