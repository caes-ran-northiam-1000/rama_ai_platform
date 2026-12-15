import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { toError } from "../../utils/assert";
import { sourceBlob } from "../../utils/source";
import { toArrayBuffer } from "../../utils/bytes";
import { runInWorker } from "../../workers/runInWorker";
import shared from "../shared/viewer.module.css";
import styles from "./PptxViewer.module.css";
import type { DeckModel, PptxRequest } from "./types";
import { SlideViewer } from "./SlideViewer";

const MAX_BYTES = 50 * 1024 * 1024;

export default function PptxViewer({ source, onError, onReady }: ViewerProps) {
  const [deck, setDeck] = useState<DeckModel | null>(null);
  const [imageUrls, setImageUrls] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    setDeck(null);

    (async () => {
      try {
        const buffer = await sourceBlob(source).arrayBuffer();
        if (buffer.byteLength > MAX_BYTES) {
          throw new Error("This presentation is larger than 50 MB.");
        }
        const result = await runInWorker<PptxRequest, DeckModel>(
          () => new Worker(new URL("./parse.worker.ts", import.meta.url), { type: "module" }),
          { buffer },
          [buffer],
          controller.signal,
        );
        if (cancelled) return;
        setDeck(result);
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

  // Object URLs for images, revoked when the deck changes or the viewer unmounts
  useEffect(() => {
    if (!deck) {
      setImageUrls([]);
      return;
    }
    const urls = deck.images.map((image) =>
      URL.createObjectURL(new Blob([toArrayBuffer(image.bytes)], { type: image.mime })),
    );
    setImageUrls(urls);
    return () => urls.forEach((url) => URL.revokeObjectURL(url));
  }, [deck]);

  if (!deck) return <p className={shared.notice}>Opening presentation…</p>;

  if (deck.slides.length === 0) {
    return <p className={shared.notice}>This presentation has no slides to show.</p>;
  }

  return (
    <div className={shared.root}>
      {deck.truncated && (
        <p className={shared.notice} role="status">
          Showing the first 300 slides of this presentation.
        </p>
      )}
      <div className={shared.scroll}>
        <div className={styles.deck}>
          {deck.slides.map((slide) => (
            <SlideViewer key={slide.number} slide={slide} deck={deck} imageUrls={imageUrls} />
          ))}
        </div>
      </div>
    </div>
  );
}
