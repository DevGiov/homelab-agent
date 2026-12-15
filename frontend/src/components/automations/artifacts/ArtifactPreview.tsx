import React, { useMemo } from 'react';
import { ShieldCheck } from 'lucide-react';
import type { AutomationArtifact } from '../../../api/artifacts';
import { artifactKind } from '../../../utils/artifactFiles';
import { parseCsv, prettyJson, PREVIEW_SANDBOX, previewDocument, svgDataUrl } from '../../../utils/artifactPreview';
import { MarkdownRenderer } from '../../MarkdownRenderer';

/** Righe di un CSV mostrate in anteprima: il file intero si scarica. */
export const CSV_ROW_CAP = 200;

export const ISOLATION_NOTE = "Anteprima isolata: nessun accesso alla rete né all'app";

type Previewable = Pick<AutomationArtifact, 'name' | 'storage_uri' | 'mime_type' | 'content'> & { title?: string };

const pre =
  'font-mono text-xs p-3 sm:p-4 bg-bg/60 border border-border/80 rounded-xl overflow-auto text-fg whitespace-pre-wrap [overflow-wrap:anywhere] leading-relaxed';

const CsvTable: React.FC<{ content: string }> = ({ content }) => {
  const rows = useMemo(() => parseCsv(content).filter((r) => r.some((c) => c !== '')), [content]);
  if (rows.length === 0) return <p className="text-xs text-fg-muted">Nessun contenuto.</p>;
  const [head, ...body] = rows;
  const shown = body.slice(0, CSV_ROW_CAP);
  return (
    <div className="stack-y-2 min-w-0">
      <div className="overflow-auto rounded-xl border border-border/80 max-h-[70vh]">
        <table className="text-xs w-full border-collapse">
          <thead className="bg-panel-header sticky top-0">
            <tr>
              {head.map((cell, i) => (
                <th key={i} className="text-left font-semibold text-fg px-2.5 py-1.5 border-b border-border whitespace-nowrap">
                  {cell}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row, r) => (
              <tr key={r} className="odd:bg-panel/40">
                {head.map((_, c) => (
                  <td key={c} className="px-2.5 py-1 border-b border-border/40 text-fg align-top">
                    {row[c] ?? ''}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {body.length > shown.length && (
        <p className="text-xs text-fg-muted">
          Mostro le prime {shown.length} righe di {body.length}: il file intero si scarica.
        </p>
      )}
    </div>
  );
};

/**
 * Il contenuto di un artefatto, secondo il suo tipo. L'HTML gira in un frame isolato (`sandbox="allow-scripts"`, origine
 * opaca, policy senza rete, vedi `utils/artifactPreview.ts`); l'SVG è un'immagine, mai DOM della pagina; il resto è testo.
 */
export const ArtifactPreview: React.FC<{ artifact: Previewable; className?: string }> = ({ artifact, className = '' }) => {
  const kind = artifactKind(artifact);
  const content = artifact.content || '';
  const label = artifact.title || artifact.name;

  if (!content.trim()) return <p className="text-xs text-fg-muted">Nessun contenuto nell&apos;artefatto.</p>;

  if (kind === 'html') {
    return (
      <div className={`flex flex-col gap-1.5 min-h-0 ${className}`}>
        <p className="flex items-center gap-1.5 text-xs text-fg-muted shrink-0" data-testid="preview-isolation-note">
          <ShieldCheck size={12} className="text-emerald-400 shrink-0" aria-hidden="true" />
          {ISOLATION_NOTE}
        </p>
        <iframe
          title={`Anteprima di ${label}`}
          sandbox={PREVIEW_SANDBOX}
          srcDoc={previewDocument(content)}
          referrerPolicy="no-referrer"
          className="w-full flex-1 min-h-[55vh] rounded-xl border border-border bg-white"
        />
      </div>
    );
  }
  if (kind === 'markdown') {
    return (
      <div className={`break-words overflow-x-auto ${className}`}>
        <MarkdownRenderer content={content} />
      </div>
    );
  }
  if (kind === 'json') {
    const pretty = prettyJson(content);
    return (
      <div className={`stack-y-1.5 ${className}`}>
        {pretty === null && <p className="text-xs text-amber-300">Il contenuto non è un JSON valido: lo mostro com&apos;è.</p>}
        <pre className={pre}>{pretty ?? content}</pre>
      </div>
    );
  }
  if (kind === 'csv') return <CsvTable content={content} />;
  if (kind === 'svg') {
    return (
      <div className={`flex justify-center rounded-xl border border-border/80 bg-white p-3 ${className}`}>
        <img src={svgDataUrl(content)} alt={label} className="max-w-full max-h-[70vh] object-contain" />
      </div>
    );
  }
  return <pre className={`${pre} ${className}`}>{content}</pre>;
};
