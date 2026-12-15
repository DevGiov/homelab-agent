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
