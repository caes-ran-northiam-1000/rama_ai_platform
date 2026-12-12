import type { FallbackProps } from "../../types/handler";
import { sourceName } from "../../utils/source";
import styles from "./FallbackView.module.css";

const COPY: Record<FallbackProps["reason"], { title: string; body: string }> = {
  unsupported: {
    title: "Preview not available",
    body: "This file type isn't supported yet.",
  },
  error: {
    title: "Couldn't show this file",
    body: "Something went wrong while loading the preview.",
  },
  loading: {
    title: "Loading preview…",
    body: "",
  },
};

/** Default fallback. Replace it with `fallback` in <PreviewPane>. */
export function FallbackView({ source, reason, error, detected }: FallbackProps) {
  const copy = COPY[reason];
  const name = sourceName(source);
  const ext = detected?.extension ? ` · ${detected.extension.toUpperCase()}` : "";

  return (
    <div className={styles.root} role={reason === "error" ? "alert" : "status"}>
      <p className={styles.title}>{copy.title}</p>
      {copy.body && <p className={styles.body}>{copy.body}</p>}
      <p className={styles.meta}>
        {name}
        {ext}
      </p>
      {reason === "error" && error && <pre className={styles.detail}>{error.message}</pre>}
    </div>
  );
}
