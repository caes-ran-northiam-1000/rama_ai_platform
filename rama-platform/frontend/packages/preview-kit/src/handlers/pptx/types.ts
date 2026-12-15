/** Position and size in EMU (914400 per inch). Converted to percentages when rendered. */
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface ParagraphModel {
  text: string;
  bold: boolean;
  /** Font size in points, or null when the deck doesn't set one. */
  sizePt: number | null;
}

export type SlideShape =
  | { kind: "text"; box: Box; paragraphs: ParagraphModel[] }
  | { kind: "image"; box: Box; imageIndex: number };

export interface SlideModel {
  number: number;
  title: string | null;
  shapes: SlideShape[];
}

export interface ImageAsset {
  mime: string;
  bytes: Uint8Array;
}

export interface DeckModel {
  /** Slide size in EMU. */
  width: number;
  height: number;
  slides: SlideModel[];
  images: ImageAsset[];
  /** True when the deck had more slides than the parser keeps. */
  truncated: boolean;
}

export interface PptxRequest {
  buffer: ArrayBuffer;
}
