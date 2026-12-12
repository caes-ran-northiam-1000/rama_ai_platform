export interface DocxRequest {
  buffer: ArrayBuffer;
}

export interface DocxResult {
  html: string;
  warnings: string[];
}
