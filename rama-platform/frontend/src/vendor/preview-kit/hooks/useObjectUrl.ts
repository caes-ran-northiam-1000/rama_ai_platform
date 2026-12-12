import { useEffect, useState } from "react";
import type { PreviewSource } from "../types/handler";
import { sourceBlob } from "../utils/source";

/**
 * Object URL for a local source. Revoked when the source changes or the component unmounts.
 * Returns null for URL sources and before the URL is created.
 */
export function useObjectUrl(source: PreviewSource): string | null {
  const [url, setUrl] = useState<string | null>(null);

  useEffect(() => {
    if (source.kind === "url") {
      setUrl(null);
      return;
    }
    const next = URL.createObjectURL(sourceBlob(source));
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [source]);

  return url;
}
