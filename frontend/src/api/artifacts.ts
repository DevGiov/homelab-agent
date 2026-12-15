import { http } from './http';

export interface AutomationArtifact {
  artifact_id: string;
  run_id: string;
  step_run_id?: string | null;
  name: string;
  title?: string;
  type: string;
  mime_type?: string;
  storage_uri: string;
  is_preserved?: boolean;
  is_favorite?: boolean;
  content?: string;
  created_at: string;
  automation_id?: string;
  automation_name?: string;
  run_status?: string;
  /** Dimensione del file in byte. */
  size?: number;
  /** `chat`: salvato in una conversazione o in un task; `automation`: prodotto da una run. */
  source?: ArtifactSource;
  /** La conversazione (anche quella del task), il messaggio che l'ha salvato e il task: solo per gli artefatti di chat. */
  thread_id?: string | null;
  message_id?: string | null;
  task_id?: string | null;
}

export type ArtifactSource = 'chat' | 'automation';

const artifactPath = (artifactId: string) => `/automations/artifacts/${artifactId}`;

export function fetchAllArtifacts(params?: {
  automation_id?: string;
  query?: string;
  favorite_only?: boolean;
  preserved_only?: boolean;
  thread_id?: string;
  source?: ArtifactSource;
  limit?: number;
}): Promise<AutomationArtifact[]> {
  return http.get('/automations/artifacts', {
    automation_id: params?.automation_id || undefined,
    query: params?.query || undefined,
    favorite_only: params?.favorite_only ? true : undefined,
    preserved_only: params?.preserved_only ? true : undefined,
    thread_id: params?.thread_id || undefined,
    source: params?.source || undefined,
    limit: params?.limit || 100,
  });
}

/** L'artefatto; con `content: false` senza il testo (`content` vuoto), per le schede della chat che non lo aprono. */
export function getArtifactDetails(artifactId: string, options?: { content?: boolean }): Promise<AutomationArtifact> {
  return http.get(artifactPath(artifactId), options?.content === false ? { include_content: false } : undefined);
}

export function toggleArtifactFavorite(artifactId: string): Promise<{ artifact_id: string; is_favorite: boolean }> {
  return http.patch(`${artifactPath(artifactId)}/favorite`);
}

export function toggleArtifactPreserve(artifactId: string): Promise<{ artifact_id: string; is_preserved: boolean }> {
  return http.patch(`${artifactPath(artifactId)}/preserve`);
}

export function deleteArtifact(artifactId: string): Promise<{ deleted: boolean; artifact_id: string }> {
  return http.delete(artifactPath(artifactId));
}
