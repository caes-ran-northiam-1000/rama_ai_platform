import { useEffect, useRef, useState } from "react";
import type { CompanionProps } from "preview-kit";
import { api } from "../../../lib/api/client";
import { buildFileAskPayload } from "../askClaude/buildAskPayload";
import { useAttachmentPreview } from "../attachmentPreview/AttachmentContext";
import styles from "./ImageReviewer.module.css";

interface OcrRegion {
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function parseOcrRegions(value: unknown): OcrRegion[] {
  if (!isRecord(value) || !Array.isArray(value.regions)) return [];
  return value.regions.flatMap((item) => {
    if (!isRecord(item) || typeof item.text !== "string") return [];
    const { x, y, width, height, confidence } = item;
    if (!isFiniteNumber(x) || !isFiniteNumber(y) || !isFiniteNumber(width)
      || !isFiniteNumber(height) || !isFiniteNumber(confidence)) {
      return [];
    }
    if (x < 0 || y < 0 || width <= 0 || height <= 0 || x + width > 1.001 || y + height > 1.001) {
      return [];
    }
    return [{ text: item.text, x, y, width, height, confidence }];
  });
}

export function ImageReviewer(_props: CompanionProps) {
  const { attachment, askClaude } = useAttachmentPreview();
  const imageRef = useRef<HTMLImageElement>(null);
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [regions, setRegions] = useState<OcrRegion[]>([]);
  const [activeRegion, setActiveRegion] = useState<number | null>(null);
  const [contentHash, setContentHash] = useState<string | null>(null);
  const [ocrText, setOcrText] = useState("");
  const [status, setStatus] = useState("Loading image and OCR regions…");
  const [error, setError] = useState<string | null>(null);
  const [askBusy, setAskBusy] = useState(false);
  const [question, setQuestion] = useState("");
  const [saveStatus, setSaveStatus] = useState("");

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    setImageUrl(null);
    setRegions([]);
    setActiveRegion(null);
    setContentHash(null);
    setOcrText("");
    setQuestion("");
    setStatus("Loading image and OCR regions…");
    setError(null);

    void (async () => {
      const response = await fetch(api.chat.attachmentContentUrl(attachment.id), {
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error(`Image download failed (${response.status}).`);
      const blob = await response.blob();
      if (blob.size === 0) throw new Error("The stored image is empty.");
      const file = new File([blob], attachment.name, {
        type: blob.type || attachment.media_type,
      });
      const result = await api.chat.mediaOcr(file);
      if (!active) return;
      if (result.status === "unavailable") {
        setStatus("OCR is unavailable on this server.");
      } else if (result.status === "error") {
        throw new Error(typeof result.error === "string" ? result.error : "OCR failed.");
      } else {
        setRegions(parseOcrRegions(result));
        setContentHash(typeof result.content_hash === "string" ? result.content_hash : null);
        const extracted = typeof result.text === "string" ? result.text : "";
        setOcrText(extracted);
        setStatus(extracted ? "OCR regions are ready. Select text or a box to highlight its location."
          : "OCR completed; no text was detected.");
      }
      objectUrl = URL.createObjectURL(blob);
      setImageUrl(objectUrl);
    })().catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : "The image could not be analyzed.");
    });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [attachment.id, attachment.media_type, attachment.name]);

  const downloadAnnotated = () => {
    void renderAnnotated().then(blob => {
      if (!blob) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${attachment.name.replace(/\.[^.]+$/, "") || "image"}-annotated.png`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    }).catch(cause => setError(cause instanceof Error
      ? cause.message : "The annotated image could not be created."));
  };

  const renderAnnotated = async (): Promise<Blob | null> => {
    const image = imageRef.current;
    if (!image || !image.naturalWidth || !image.naturalHeight) return null;
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth;
    canvas.height = image.naturalHeight;
    const context = canvas.getContext("2d");
    if (!context) {
      throw new Error("This browser cannot render an annotated image.");
    }
    context.drawImage(image, 0, 0);
    regions.forEach((region, index) => {
      const selected = index === activeRegion;
      context.strokeStyle = selected ? "#ff2d55" : "rgba(25, 115, 232, 0.9)";
      context.lineWidth = Math.max(2, canvas.width / 600);
      context.strokeRect(
        region.x * canvas.width,
        region.y * canvas.height,
        region.width * canvas.width,
        region.height * canvas.height,
      );
    });
    return new Promise((resolve, reject) => canvas.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(new Error("The annotated image could not be encoded."));
    }, "image/png"));
  };

  const saveAnnotated = async () => {
    setError(null);
    setSaveStatus("");
    try {
      const blob = await renderAnnotated();
      if (!blob) throw new Error("The image is not ready to save.");
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => typeof reader.result === "string"
          ? resolve(reader.result) : reject(new Error("Image encoding failed."));
        reader.onerror = () => reject(new Error("Image encoding failed."));
        reader.readAsDataURL(blob);
      });
      const artifact = await api.artifacts.create(
        `${attachment.name.replace(/\.[^.]+$/, "") || "Image"} — annotated`,
        "image",
        dataUrl,
        { provenance: {
          operation: "ocr-annotation",
          source_attachment_id: attachment.id,
          source_content_hash: contentHash,
          region_count: regions.length,
          selected_region: activeRegion,
          saved_at: new Date().toISOString(),
        } },
      );
      setSaveStatus(`Annotated image saved to Files · ${artifact.id}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The annotated image could not be saved.");
    }
  };

  const askAboutImage = async () => {
    if (!askClaude || askBusy) return;
    setAskBusy(true);
    setError(null);
    try {
      await askClaude(buildFileAskPayload({
        attachment,
        textExcerpt: ocrText,
        question: question.trim() || "Analyze this image. Answer from the image and cite visible evidence; distinguish OCR text from visual interpretation.",
        selectedEvidence: activeRegion === null ? undefined : (() => {
          const region = regions[activeRegion];
          return region
            ? `OCR text "${region.text}" at normalized image bounds x=${region.x.toFixed(3)}, y=${region.y.toFixed(3)}, width=${region.width.toFixed(3)}, height=${region.height.toFixed(3)}. Treat this as OCR evidence, not an independent visual claim.`
            : undefined;
        })(),
      }));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The image could not be added to Chat.");
    } finally {
      setAskBusy(false);
    }
  };

  return (
    <section className={styles.root} aria-label="Image OCR annotations">
      {imageUrl && (
        <div className={styles.imageViewport}>
          <img ref={imageRef} src={imageUrl} alt={`Analyzed ${attachment.name}`} />
          {regions.map((region, index) => (
            <button
              key={`${region.x}-${region.y}-${index}`}
              type="button"
              className={`${styles.region}${activeRegion === index ? ` ${styles.active}` : ""}`}
              style={{
                left: `${region.x * 100}%`,
                top: `${region.y * 100}%`,
                width: `${region.width * 100}%`,
                height: `${region.height * 100}%`,
              }}
              aria-label={`Highlight OCR text: ${region.text}`}
              aria-pressed={activeRegion === index}
              onClick={() => setActiveRegion(index)}
            />
          ))}
        </div>
      )}
      <p className={error ? styles.error : styles.status} role={error ? "alert" : "status"}>
        {error ?? status}
      </p>
      {regions.length > 0 && (
        <>
          <div className={styles.textRegions} aria-label="Detected text regions">
            {regions.map((region, index) => (
              <button
                key={`${region.x}-${region.y}-${index}`}
                type="button"
                aria-pressed={activeRegion === index}
                className={activeRegion === index ? styles.selectedText : ""}
                onClick={() => setActiveRegion(index)}
              >
                <span>{region.text}</span>
                <small>{Math.round(region.confidence)}%</small>
              </button>
            ))}
          </div>
          <button type="button" className={styles.download} onClick={downloadAnnotated}>
            Download annotated image
          </button>
          <button type="button" className={styles.download} onClick={() => void saveAnnotated()}>
            Save annotated image to Files
          </button>
        </>
      )}
      {askClaude && <form className={styles.askForm} onSubmit={event => {
        event.preventDefault();
        void askAboutImage();
      }}>
        <label className="sr-only" htmlFor="image-review-question">Ask about this image</label>
        <input id="image-review-question" className={styles.question}
          value={question} onChange={event => setQuestion(event.target.value)}
          placeholder={activeRegion === null ? "Ask a question about this image…" : "Ask about the selected text region…"} />
        <button type="submit" className={styles.download} disabled={askBusy}>
          {askBusy ? "Preparing image context…" : "Ask Rama"}
        </button>
      </form>}
      {saveStatus && <p className={styles.status} role="status">{saveStatus}</p>}
      {contentHash && <small className={styles.provenance}>Local OCR · SHA-256 {contentHash}</small>}
    </section>
  );
}
