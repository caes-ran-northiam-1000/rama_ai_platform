import type { CSSProperties } from "react";
import type { Box, DeckModel, SlideModel, SlideShape } from "./types";
import styles from "./PptxViewer.module.css";

const EMU_PER_PT = 12700;
const DEFAULT_PT = 18;

export interface SlideViewerProps {
  slide: SlideModel;
  deck: DeckModel;
  imageUrls: readonly string[];
}

export function SlideViewer({ slide, deck, imageUrls }: SlideViewerProps) {
  const label = slide.title ? `Slide ${slide.number}: ${slide.title}` : `Slide ${slide.number}`;
  return (
    <div className={styles.item}>
      <p className={styles.caption}>{label}</p>
      <section className={styles.slide} aria-label={label} style={{ aspectRatio: `${deck.width} / ${deck.height}` }}>
        {slide.shapes.map((shape, index) => <ShapeView key={index} shape={shape} deck={deck} imageUrls={imageUrls} />)}
      </section>
    </div>
  );
}

function ShapeView({ shape, deck, imageUrls }: { shape: SlideShape; deck: DeckModel; imageUrls: readonly string[] }) {
  const style = boxStyle(shape.box, deck);
  if (shape.kind === "image") {
    const url = imageUrls[shape.imageIndex];
    return url ? <img className={`${styles.abs} ${styles.img}`} style={style} src={url} alt="" /> : null;
  }
  return (
    <div className={styles.abs} style={style}>
      {shape.paragraphs.map((paragraph, index) => {
        const pointSize = paragraph.sizePt ?? DEFAULT_PT;
        const fontSize = `${((pointSize * EMU_PER_PT) / deck.width) * 100}cqw`;
        return <p key={index} className={`${styles.para} ${paragraph.bold ? styles.bold : ""}`} style={{ fontSize, minHeight: paragraph.text ? undefined : "0.8em" }}>{paragraph.text}</p>;
      })}
    </div>
  );
}

function boxStyle(box: Box, deck: DeckModel): CSSProperties {
  return {
    left: `${(box.x / deck.width) * 100}%`,
    top: `${(box.y / deck.height) * 100}%`,
    width: `${(box.w / deck.width) * 100}%`,
    height: `${(box.h / deck.height) * 100}%`,
  };
}
