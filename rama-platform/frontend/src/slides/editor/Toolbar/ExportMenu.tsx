import { useRef, useState } from 'react';
import { createExportContext, downloadExport, ExportAbortedError, runExport } from '../../adapters/export';
import { requireDeck } from '../../store';
import { useEditorContext } from '../EditorContext';

export function ExportMenu() {
  const { storage, features } = useEditorContext();
  const [busy, setBusy] = useState<string | null>(null);
  const [progress, setProgress] = useState('');
  const [message, setMessage] = useState('');
  const abort = useRef<AbortController | null>(null);

  const formats = [
    { id: 'pptx', label: 'PowerPoint', on: features.exportPptx },
    { id: 'pdf', label: 'PDF', on: features.exportPdf },
    { id: 'png', label: 'PNG images', on: true },
    { id: 'json', label: 'Deck file', on: true },
  ].filter((f) => f.on);

  const run = async (id: string) => {
    abort.current = new AbortController();
    setBusy(id);
    setMessage('');
    try {
      const ctx = createExportContext(requireDeck(), storage, {
        signal: abort.current.signal,
        onProgress: (done, total, label) => setProgress(`${label ?? ''} ${done}/${total}`.trim()),
      });
      const result = await runExport(id, ctx);
      downloadExport(result);
      setMessage(result.warnings.join(' '));
    } catch (e) {
      if (!(e instanceof ExportAbortedError)) setMessage(e instanceof Error ? e.message : 'Export failed.');
    } finally {
      setBusy(null);
      setProgress('');
    }
  };

  return (
    <details className="sl-menu">
      <summary className="sl-btn">Export ▾</summary>
      <div className="sl-menu__list">
        {formats.map((f) => (
          <button key={f.id} type="button" className="sl-btn" disabled={!!busy} onClick={() => void run(f.id)}>
            {busy === f.id ? `Exporting… ${progress}` : f.label}
          </button>
        ))}
        {busy && <button type="button" className="sl-btn" onClick={() => abort.current?.abort()}>Cancel</button>}
        {message && <small role="status">{message}</small>}
      </div>
    </details>
  );
}
