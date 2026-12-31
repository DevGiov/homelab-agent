// La percezione (backend: docs/perception/PERCEPTION_DESIGN.md, sezioni 10-13): proposte da decidere, fonti e stato.
import { apiUrl, fetchWithKey, http } from './http';
import type { SettingField } from './settings';

export type ProposalStatus = 'pending' | 'accepting' | 'accepted' | 'dismissed';

export type ProposalResult =
  | { kind: 'calendar_event'; uid: string; status?: string }
  | { kind: 'memory'; fact_id: number; created: boolean }
  | { kind: 'conversation'; thread_id: string }
  | { kind: 'acknowledged' }
  | { kind: 'note'; created?: boolean }
  | { kind: 'rule'; procedure_id: number; created: boolean }
  | { kind: 'project'; slug: string };

/** Una prova di una proposta della revisione: la frase di una conversazione che c'è ancora, e che cosa è andato male. */
export interface ProposalEvidence {
  thread_id: string;
  title: string;
  quote: string;
  summary: string;
}

export interface Proposal {
  id: string;
  /** `task`, `calendar_event`, `memory`, `question`, `alert`, `note`, `project`, `rule`, `fix`; il backend può aggiungerne. */
  type: string;
  status: ProposalStatus;
  title: string;
  details: string;
  /** Le parole da cui nasce; vuote dopo i giorni di conservazione. */
  quote: string;
  date_said: string;
  /** `AAAA-MM-GG` o `AAAA-MM-GGTHH:MM`, ora di Roma; vuota se non c'è. */
  date: string;
  reason: string;
  source_id: string;
  observed_at: string;
  created_at: string;
  decided_at: string | null;
  /** Quante volte è tornata dopo la prima. */
  merged: number;
  interrupt: boolean;
  expires_at: string | null;
  result: ProposalResult | null;
  /** Solo per `project`: gli appunti da cui nasce e il progetto a cui si aggiungono (null o assente: uno nuovo). */
  notes?: Array<{ id: string; text: string }>;
  project?: { slug: string; title: string } | null;
  /** Solo per una proposta nata da un'email; dopo i giorni di conservazione i due campi sono vuoti. */
  mail?: { from: string; subject: string };
  /** Solo per `rule` e `fix` (docs/review/REVIEW_DESIGN.md): da che cosa nascono. */
  evidence?: ProposalEvidence[];
  /** Solo per `rule`: lo strumento di cui parla la regola. */
  tool?: string;
}

export interface ProposalEdits {
  title?: string;
  details?: string;
  date?: string;
  /** Il sì alla domanda del controllo delle uscite (409 `flow_denied`). */
  allow_exit?: boolean;
}

export interface ProposalPage {
  proposals: Proposal[];
  total: number;
}

const path = (id: string) => `/proposals/${encodeURIComponent(id)}`;

// Gli «scarta» partiti lasciando la pagina: chi rilegge l'elenco li aspetta, o li rivedrebbe ancora in attesa
const leaving = new Set<Promise<unknown>>();

export async function listProposals(params: { status?: ProposalStatus; limit: number; offset?: number }): Promise<ProposalPage> {
  await Promise.all(leaving);
  return http.get('/proposals', params);
}

export function acceptProposal(id: string, edits: ProposalEdits): Promise<{ proposal: Proposal; already: boolean }> {
  return http.post(`${path(id)}/accept`, edits);
}

export function dismissProposal(id: string): Promise<{ proposal: Proposal }> {
  return http.post(`${path(id)}/dismiss`);
}

/** Lo «scarta» mandato mentre si lascia la pagina: con `keepalive` arriva anche se la pagina si chiude. */
export function dismissProposalOnLeave(id: string): Promise<void> {
  const sent = fetchWithKey(apiUrl(`${path(id)}/dismiss`), { method: 'POST', keepalive: true })
    .then(
      () => undefined,
      // Non è arrivato: la proposta resta in attesa e la si ritrova nell'elenco
      () => undefined,
    )
    .finally(() => leaving.delete(sent));
  leaving.add(sent);
  return sent;
}

export type ListeningMode = 'on_request' | 'scheduled' | 'continuous';

export interface Threshold {
  min: number | null;
  max: number | null;
  change: number | null;
}

export interface PerceptionSource {
  source_id: string;
  mode: ListeningMode;
  enabled: boolean;
  /** `HH:MM-HH:MM`, ora di Roma; vuoto = nessuno. */
  quiet_hours: string;
  scheduled_hours: string;
  thresholds: Record<string, Threshold>;
  created_at: string;
  last_seen: string | null;
}

export type SourceChanges = Partial<Pick<PerceptionSource, 'mode' | 'enabled' | 'quiet_hours' | 'scheduled_hours' | 'thresholds'>>;

export async function listSources(): Promise<PerceptionSource[]> {
  return (await http.get<{ sources: PerceptionSource[] }>('/perception/sources')).sources;
}

/** Cambia solo i campi mandati; `thresholds` sostituisce tutte le soglie. */
export function changeSource(id: string, changes: SourceChanges): Promise<PerceptionSource> {
  return http.patch(`/perception/sources/${encodeURIComponent(id)}`, changes);
}

export interface PerceptionStatus {
  enabled: boolean;
  /** Numeri per passo, da sempre e di oggi: quelli a zero mancano. */
  counts: Record<string, number>;
  today: Record<string, number>;
  waiting: Record<string, number>;
  last_error: { stage: string; error: string; at: string } | null;
}

export function getPerceptionStatus(): Promise<PerceptionStatus> {
  return http.get('/perception/status');
}

export interface PerceptionSettings {
  enabled: SettingField<boolean>;
  retention_days: SettingField<number>;
  alerts_per_day: SettingField<number>;
  quiet_hours: SettingField<string>;
  mail_minutes: SettingField<number>;
}

export type PerceptionField = keyof PerceptionSettings;

export function getPerceptionSettings(): Promise<PerceptionSettings> {
  return http.get('/settings/perception');
}

export function patchPerceptionSettings(fields: Partial<Record<PerceptionField, boolean | number | string>>): Promise<PerceptionSettings> {
  return http.patch('/settings/perception', { fields });
}

/** Una casella di posta come la legge la percezione (docs/perception/MAIL_CONTRACT.md): una per integrazione `email`. */
export interface Mailbox {
  integration_id: string;
  name: string;
  enabled: boolean;
  folder: string;
  /** Legge anche newsletter e invii massivi. */
  include_bulk: boolean;
  checked_at: string | null;
  /** Perché l'ultima lettura non è riuscita; vuoto se è andata bene. */
  error: string;
  counts: { read: number; bulk: number; proposals: number };
}

export type MailboxChanges = Partial<Pick<Mailbox, 'enabled' | 'folder' | 'include_bulk'>>;

const mailbox = (id: string) => `/perception/mail/${encodeURIComponent(id)}`;

export async function listMailboxes(): Promise<Mailbox[]> {
  return (await http.get<{ mailboxes: Mailbox[] }>('/perception/mail')).mailboxes;
}

/** Accendendo, il backend prima prova a collegarsi: 409 `mail_unreachable` con il motivo. */
export function changeMailbox(id: string, changes: MailboxChanges): Promise<Mailbox> {
  return http.patch(mailbox(id), changes);
}

/** Legge subito la casella: torna quando il giro è finito. */
export function checkMailbox(id: string): Promise<Mailbox> {
  return http.post(`${mailbox(id)}/check`);
}
