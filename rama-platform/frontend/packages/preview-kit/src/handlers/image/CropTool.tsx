import { useRef, useState, type PointerEvent } from "react";

export interface CropToolProps {
  src: string;
  alt: string;
  onApply: (blob: Blob) => void;
  onCancel?: () => void;
}

interface Rect { x: number; y: number; width: number; height: number }

/** Simple drag-to-select image cropper. The result is exported as PNG. */
export function CropTool({ src, alt, onApply, onCancel }: CropToolProps) {
  const imageRef = useRef<HTMLImageElement>(null);
  const [selection, setSelection] = useState<Rect | null>(null);
  const dragStart = useRef<{ x: number; y: number } | null>(null);

  const position = (event: PointerEvent<HTMLDivElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
      y: Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)),
    };
  };
  const start = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    dragStart.current = position(event);
    setSelection({ ...dragStart.current, width: 0, height: 0 });
  };
  const move = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragStart.current) return;
    const point = position(event);
    const origin = dragStart.current;
    setSelection({ x: Math.min(origin.x, point.x), y: Math.min(origin.y, point.y), width: Math.abs(point.x - origin.x), height: Math.abs(point.y - origin.y) });
  };
  const finish = () => { dragStart.current = null; };

  const apply = () => {
    const image = imageRef.current;
    if (!image || !selection || selection.width < 0.01 || selection.height < 0.01) return;
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(selection.width * image.naturalWidth));
    canvas.height = Math.max(1, Math.round(selection.height * image.naturalHeight));
    const context = canvas.getContext("2d");
    if (!context) return;
    context.drawImage(image,
      Math.round(selection.x * image.naturalWidth), Math.round(selection.y * image.naturalHeight),
      canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((blob) => { if (blob) onApply(blob); }, "image/png");
  };

  return (
    <section aria-label="Crop image">
      <div
        onPointerDown={start}
        onPointerMove={move}
        onPointerUp={finish}
        onPointerCancel={finish}
        style={{ position: "relative", display: "inline-block", maxWidth: "100%", lineHeight: 0, touchAction: "none", cursor: "crosshair" }}
      >
        <img ref={imageRef} src={src} alt={alt} draggable={false} style={{ display: "block", maxWidth: "100%", maxHeight: "65vh" }} />
        {selection && (
          <span aria-hidden="true" style={{ position: "absolute", left: `${selection.x * 100}%`, top: `${selection.y * 100}%`, width: `${selection.width * 100}%`, height: `${selection.height * 100}%`, border: "2px solid #fff", outline: "1px solid #111", background: "rgba(40, 120, 220, .18)" }} />
        )}
      </div>
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <button type="button" onClick={apply} disabled={!selection || selection.width < 0.01 || selection.height < 0.01}>Apply crop</button>
        <button type="button" onClick={() => setSelection(null)} disabled={!selection}>Clear selection</button>
        {onCancel && <button type="button" onClick={onCancel}>Cancel</button>}
      </div>
    </section>
  );
}
