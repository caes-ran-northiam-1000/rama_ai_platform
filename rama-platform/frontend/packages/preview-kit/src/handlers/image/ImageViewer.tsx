import { useEffect, useState } from "react";
import type { ViewerProps } from "../../types/handler";
import { useObjectUrl } from "../../hooks/useObjectUrl";
import { sourceName } from "../../utils/source";
import shared from "../shared/viewer.module.css";
import styles from "./ImageViewer.module.css";
import { CropTool } from "./CropTool";

/** Zoom is relative to the fitted width (1 = fit). */
const ZOOM_STEPS = [0.25, 0.5, 1, 1.5, 2, 3, 4] as const;

function stepZoom(current: number, direction: 1 | -1): number {
  if (direction === 1) return ZOOM_STEPS.find((s) => s > current) ?? current;
  return [...ZOOM_STEPS].reverse().find((s) => s < current) ?? current;
}

export default function ImageViewer({ source, onError, onReady, session }: ViewerProps) {
  const url = useObjectUrl(source);
  const name = sourceName(source);
  const [zoom, setZoom] = useState(1);
  const [rotation, setRotation] = useState(0);
  const [cropping, setCropping] = useState(false);

  const external = session?.placement === "external";
  const sizeStyle = zoom === 1 ? { maxWidth: "100%" } : { width: `${zoom * 100}%`, maxWidth: "none" };
  const zoomIn = () => setZoom((z) => stepZoom(z, 1));
  const zoomOut = () => setZoom((z) => stepZoom(z, -1));
  const rotateLeft = () => setRotation((r) => (r + 270) % 360);
  const rotateRight = () => setRotation((r) => (r + 90) % 360);
  const toggleCrop = () => setCropping((active) => !active);

  // Publish controls for an external toolbar; clear them on unmount
  useEffect(() => {
    if (!session) return;
    session.setControls({
      zoom: {
        label: zoom === 1 ? "Fit" : `${Math.round(zoom * 100)}%`,
        canIn: stepZoom(zoom, 1) !== zoom,
        canOut: stepZoom(zoom, -1) !== zoom,
        in: zoomIn,
        out: zoomOut,
      },
      rotate: { left: rotateLeft, right: rotateRight },
      crop: { active: cropping, toggle: toggleCrop },
    });
  }, [session, zoom, cropping]);

  useEffect(() => () => session?.setControls(null), [session]);

  if (cropping && url) {
    return (
      <div className={shared.root}>
        <div className={shared.scroll}>
          <CropTool
            src={url}
            alt={name}
            onApply={(blob) => {
              session?.publishCrop(blob);
              setCropping(false);
            }}
            onCancel={() => setCropping(false)}
          />
        </div>
      </div>
    );
  }

  return (
    <div className={shared.root}>
      {!external && (
        <div className={shared.toolbar}>
          <button type="button" className={shared.button} aria-label="Zoom out" onClick={zoomOut}>
            −
          </button>
          <span className={shared.muted} aria-live="polite">
            {zoom === 1 ? "Fit" : `${Math.round(zoom * 100)}%`}
          </span>
          <button type="button" className={shared.button} aria-label="Zoom in" onClick={zoomIn}>
            +
          </button>
          <button type="button" className={shared.button} onClick={() => setZoom(1)}>
            Reset zoom
          </button>
          <span className={shared.spacer} />
          <button type="button" className={shared.button} aria-label="Rotate left" onClick={rotateLeft}>
            ↺
          </button>
          <button type="button" className={shared.button} aria-label="Rotate right" onClick={rotateRight}>
            ↻
          </button>
          <button type="button" className={shared.button} onClick={toggleCrop}>
            Crop
          </button>
        </div>
      )}
      <div className={shared.scroll}>
        {url && (
          <img
            className={styles.image}
            src={url}
            alt={name}
            style={{ ...sizeStyle, transform: `rotate(${rotation}deg)` }}
            onLoad={() => onReady?.()}
            onError={() => onError(new Error(`Couldn't display ${name}`))}
          />
        )}
      </div>
    </div>
  );
}
