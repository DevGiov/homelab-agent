import { http } from './http';
import type { SensitivityLevel } from '../utils/sensitivity';

export interface KbDocument {
  filename: string;
  doc_id?: string;
  source?: string;
  chunks: number;
  /** Etichetta del documento (default interni). */
  sensitivity?: SensitivityLevel;
  /** Pagine che sono immagini, se ce ne sono ancora da leggere o non riuscite. `waiting`: perché la lettura è ferma. */
  reading?: { total: number; pending: number; failed: number; waiting: string };
}

export interface KbUploadResponse {
  status: string;
  chunks_indexed: number;
  chunks_total?: number;
  filename: string;
  pages_to_read: number;
}

export async function listKbDocuments(): Promise<KbDocument[]> {
  const res = await http.get<{ documents: KbDocument[] }>('/kb/documents');
  return res.documents;
}

export function uploadKbDocument(
  fileOrPayload: File | { filename: string; content: string },
  sensitivity: SensitivityLevel = 'internal'
): Promise<KbUploadResponse> {
  if (fileOrPayload instanceof File) {
    const formData = new FormData();
    formData.append('file', fileOrPayload);
    formData.append('sensitivity', sensitivity);
    return http.post('/kb/documents', formData);
  }
  return http.post('/kb/documents', { ...fileOrPayload, sensitivity });
}

export function setKbDocumentSensitivity(filename: string, sensitivity: SensitivityLevel): Promise<{ chunks: number }> {
  return http.put(`/kb/documents/${encodeURIComponent(filename)}/sensitivity`, { sensitivity });
}

/** Riprova le pagine che il modello non è riuscito a leggere. */
export function readKbDocumentAgain(filename: string): Promise<{ pages_to_read: number }> {
  return http.post(`/kb/documents/${encodeURIComponent(filename)}/read`, {});
}

export function deleteKbDocument(filename: string): Promise<{ status: string; chunks_deleted: number }> {
  return http.delete(`/kb/documents/${encodeURIComponent(filename)}`);
}

export interface KbSearchResult {
  filename: string;
  doc_id?: string;
  chunks: Array<{ content: string; score: number; chunk_index?: number; page?: number; read_from_image?: boolean }>;
}

export async function searchKb(query: string, k = 8): Promise<KbSearchResult[]> {
  const res = await http.get<{ results: KbSearchResult[] }>('/kb/search', { query, k });
  return res.results;
}
