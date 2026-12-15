/** Saves text as a file using a temporary object URL. */
export function downloadText(filename: string, text: string, mime = 'text/markdown'): void {
  const blob = new Blob([text], { type: `${mime};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** A filename that is safe on common operating systems, ending in .md. */
export function safeFilename(name: string): string {
  const base = name.replace(/[\\/:*?"<>|]+/g, '').trim().slice(0, 60) || 'list';
  return `${base}.md`;
}
