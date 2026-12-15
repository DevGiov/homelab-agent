import type { AutomationArtifact } from '../api/artifacts';

const EXTENSIONS: Record<string, string> = {
  'text/markdown': 'md', 'text/html': 'html', 'application/json': 'json', 'text/csv': 'csv', 'text/plain': 'txt',
  'image/svg+xml': 'svg', 'application/xml': 'xml', 'text/javascript': 'js', 'text/css': 'css', 'text/x-python': 'py',
  'application/yaml': 'yaml',
};

/** Il nome del file da scaricare: l'estensione del file salvato, altrimenti quella del MIME type, altrimenti `.md`. */
export function artifactFileName(artifact: Pick<AutomationArtifact, 'name' | 'storage_uri' | 'mime_type'>): string {
  const base = (artifact.name || 'report').replace(/[\\/:*?"<>|]+/g, '').replace(/\s+/g, '_') || 'report';
  const stored = /\.([a-z0-9]{1,8})$/i.exec(artifact.storage_uri || '')?.[1]?.toLowerCase();
  const ext = stored || EXTENSIONS[artifact.mime_type || ''] || 'md';
  return base.toLowerCase().endsWith(`.${ext}`) ? base : `${base}.${ext}`;
}

/** Scarica l'artefatto come file: il testo nel browser, col nome e l'estensione di `artifactFileName`. Restituisce il nome. */
export function downloadArtifact(artifact: Pick<AutomationArtifact, 'name' | 'storage_uri' | 'mime_type' | 'content'>): string {
  const filename = artifactFileName(artifact);
  const type = `${artifact.mime_type || 'text/markdown'};charset=utf-8`;
  const url = URL.createObjectURL(new Blob([artifact.content || ''], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return filename;
}

/** Come si mostra il contenuto di un artefatto (e quale icona ha la sua scheda). */
export type ArtifactKind = 'html' | 'markdown' | 'json' | 'csv' | 'svg' | 'text';

const KIND_BY_EXTENSION: Record<string, ArtifactKind> = {
  html: 'html', htm: 'html', md: 'markdown', markdown: 'markdown', json: 'json', csv: 'csv', svg: 'svg',
};
const KIND_BY_MIME: Record<string, ArtifactKind> = {
  'text/html': 'html', 'text/markdown': 'markdown', 'application/json': 'json', 'text/csv': 'csv', 'image/svg+xml': 'svg',
};

const extensionOf = (name?: string | null) => /\.([a-z0-9]{1,8})$/i.exec(name || '')?.[1]?.toLowerCase();

export const KIND_LABELS: Record<ArtifactKind, string> = {
  html: 'Pagina HTML', markdown: 'Markdown', json: 'JSON', csv: 'CSV', svg: 'Immagine SVG', text: 'Testo',
};

/**
 * Il tipo di contenuto: prima l'estensione del file salvato (i vecchi artefatti HTML avevano il MIME `text/plain`), poi il
 * MIME type, poi l'estensione del nome. Un file con un'altra estensione (codice, log) è testo; senza indizi, Markdown: il
 * formato dei report.
 */
export function artifactKind(artifact: Pick<AutomationArtifact, 'name' | 'storage_uri' | 'mime_type'>): ArtifactKind {
  const stored = extensionOf(artifact.storage_uri);
  const fromStored = stored ? KIND_BY_EXTENSION[stored] : undefined;
  if (fromStored) return fromStored;
  const mime = (artifact.mime_type || '').split(';')[0].trim().toLowerCase();
  if (KIND_BY_MIME[mime]) return KIND_BY_MIME[mime];
  const named = extensionOf(artifact.name);
  if (named && KIND_BY_EXTENSION[named]) return KIND_BY_EXTENSION[named];
  if (stored || mime.startsWith('text/') || mime.startsWith('application/')) return 'text';
  return 'markdown';
}

/** "820 B", "12,4 KB", "1,2 MB". */
export function formatSize(bytes?: number | null): string {
  if (bytes === undefined || bytes === null || bytes < 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  const fmt = (n: number) => n.toLocaleString('it-IT', { maximumFractionDigits: 1 });
  return bytes < 1024 * 1024 ? `${fmt(bytes / 1024)} KB` : `${fmt(bytes / 1024 / 1024)} MB`;
}

/** I nomi con cui il modello chiama il tool che salva un artefatto (gli stessi del backend). */
const SAVE_TOOLS = new Set(['save_artifact', 'save_report', 'file_write', 'write_file', 'save_file', 'save_briefing_artifact']);

export interface SavedArtifactRef {
  artifact_id: string;
  title?: string;
  mime_type?: string;
  size?: number;
}

/** Gli artefatti salvati dai passi `save_artifact` della trace di un messaggio, nell'ordine, senza doppioni. */
export function savedArtifacts(trace: ReadonlyArray<{ tool_name: string; result?: unknown; output?: unknown }> | undefined): SavedArtifactRef[] {
  const found = new Map<string, SavedArtifactRef>();
  for (const step of trace ?? []) {
    if (!SAVE_TOOLS.has(step.tool_name)) continue;
    const result = (step.result ?? step.output) as Record<string, unknown> | undefined;
    const id = result && typeof result === 'object' ? result.artifact_id : undefined;
    if (typeof id !== 'string' || !id || found.has(id)) continue;
    found.set(id, {
      artifact_id: id,
      title: typeof result?.title === 'string' ? result.title : undefined,
      mime_type: typeof result?.mime_type === 'string' ? result.mime_type : undefined,
      size: typeof result?.size === 'number' ? result.size : undefined,
    });
  }
  return [...found.values()];
}
