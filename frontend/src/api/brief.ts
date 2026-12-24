// «Migliora la richiesta» (backend: app/api/routes/brief.py): riscrive il testo del campo prima dell'invio.
import type { SensitivityLevel } from '../utils/sensitivity';
import { http } from './http';

export interface Brief {
  prompt: string;
  /** Il dato che manca per cominciare; null = la riscrittura basta. */
  question: string | null;
}

export interface BriefOptions {
  threadId?: string | null;
  provider?: string;
  model?: string;
  incognito?: boolean;
  /** Solo per una conversazione nuova con Pulita accesa: di quella salvata il backend sa già. */
  clean?: boolean;
  sensitivity?: SensitivityLevel;
}

export const improveRequest = (text: string, options: BriefOptions = {}): Promise<Brief> =>
  http.post('/brief', {
    text,
    thread_id: options.threadId ?? undefined,
    provider: options.provider,
    model: options.model,
    incognito: options.incognito,
    clean: options.clean,
    sensitivity: options.sensitivity,
  });
