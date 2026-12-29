import { http } from './http';
import type { SensitivityLevel } from '../utils/sensitivity';
import type { SettingField } from './settings';

export type HostOrigin = 'default' | 'user' | 'approval';

export interface AllowedHost {
  host: string;
  note: string;
  origin: HostOrigin;
  created_at: string;
}

export interface AllowedHostsResponse {
  hosts: AllowedHost[];
  defaults: string[];
}

export interface RestoreDefaultsResponse {
  added: number;
  hosts: AllowedHost[];
}

export function listAllowedHosts(): Promise<AllowedHostsResponse> {
  return http.get<AllowedHostsResponse>('/security/allowed-hosts');
}

export function addAllowedHost(host: string, note = ''): Promise<AllowedHost> {
  return http.post<AllowedHost>('/security/allowed-hosts', { host, note });
}

export function removeAllowedHost(host: string): Promise<{ removed: string }> {
  return http.delete<{ removed: string }>(`/security/allowed-hosts/${encodeURIComponent(host)}`);
}

export function restoreDefaultHosts(): Promise<RestoreDefaultsResponse> {
  return http.post<RestoreDefaultsResponse>('/security/allowed-hosts/defaults');
}

// --- Classificazione dei server MCP (sensibilità dei dati, app/security/flows.py) ---

export interface McpFlowSetting {
  /** Nome del server MCP (il prefisso dei tool, es. `files` per `files__read`) o nome completo di un tool. */
  scope: string;
  result_label: SensitivityLevel;
  result_untrusted: boolean;
  clearance: SensitivityLevel;
}

export interface McpFlowsResponse {
  scopes: McpFlowSetting[];
  /** Come vale un server non classificato: il più stretto. */
  default: Omit<McpFlowSetting, 'scope'>;
}

export function listMcpFlows(): Promise<McpFlowsResponse> {
  return http.get<McpFlowsResponse>('/security/mcp-flows');
}

export function saveMcpFlow(scope: string, setting: Omit<McpFlowSetting, 'scope'>): Promise<McpFlowSetting> {
  return http.put<McpFlowSetting>(`/security/mcp-flows/${encodeURIComponent(scope)}`, setting);
}

export function deleteMcpFlow(scope: string): Promise<{ removed: string }> {
  return http.delete<{ removed: string }>(`/security/mcp-flows/${encodeURIComponent(scope)}`);
}

// --- Uscite di dati nell'audit ---

export interface DataExitDestination {
  destination: string;
  allow: number;
  ask: number;
  approved: number;
  deny: number;
  lowered: number;
  /** Uscite consentite perché gli argomenti sono stati riscritti senza i dati riservati del turno. */
  clean?: number;
  /** Fermate solo da parti riservate che il modello locale dice non rivelate (design della sensibilità 9.8, 9.9). */
  memory_not_disclosed?: number;
  /** Coperte da un permesso già dato per la chat (non sono risposte a una conferma). */
  permitted?: number;
  /** Quota delle conferme chieste nel periodo approvate così com'erano (approved / ask); null senza conferme. */
  approved_share?: number | null;
  labels: Record<string, number>;
}

export interface DataExitEvent {
  timestamp: string;
  thread_id: string | null;
  automation_id: string | null;
  tool_name: string;
  label: string;
  destination: string;
  flow: 'ask' | 'deny' | 'lowered';
  summary: string;
}

export interface DataExitSummary {
  hours: number;
  destinations: DataExitDestination[];
  recent: DataExitEvent[];
}

export function getDataExitSummary(hours = 168): Promise<DataExitSummary> {
  return http.get<DataExitSummary>('/security/flows', { hours });
}

// --- Modalità Auto (docs/security/AUTO_MODE_DESIGN.md, sezione 12) ---
// Tutti i tipi dell'Auto stanno qui: se il backend cambia un nome, si allinea questo blocco e nient'altro.

/** Decisione del revisore. Il backend scrive `approve` | `deny` | `ask`; `normalizeAutoDecision` accetta anche `approved`, `auto_denied`, ... */
export type AutoDecision = 'approve' | 'deny' | 'ask';

/** Fase del revisore: `shadow` registra e chiede comunque all'utente, `on` applica le approvazioni (il resto va all'utente). */
export type AutoPhase = 'shadow' | 'on';

/** Il valore della fase ombra, qui sola volta: fuori da `api/` la parola intera è una taglia di Tailwind 3 per tailwindClasses.test.ts. */
export const AUTO_PHASE_SHADOW: AutoPhase = 'shadow';

/** Come una classe di azione è trattata: `auto` il revisore può approvare da solo, `ask` decide sempre l'utente. */
export type AutoClassMode = 'auto' | 'ask';

/** 12.6: `auto_review` di una richiesta di approvazione (pending-approvals API ed evento `approval_required`). */
export interface AutoReview {
  decision: AutoDecision;
  reason: string;
  rule?: string | null;
  phase: AutoPhase;
  model?: string | null;
  class: string;
}

/** 12.6: passo della trace eseguito per un'approvazione automatica. */
export interface AutoApproved {
  reason: string;
  class: string;
}

/** 12.5: una classe di azione del catalogo restituito da `GET /v1/settings/auto_mode`. */
export interface AutoClassInfo {
  id: string;
  label: string;
  description: string;
  locked: boolean;
  default: AutoClassMode;
}

/** Una regola in prova: `off` spenta, `shadow` si registra soltanto cosa avrebbe fatto, `on` vale. */
export type AutoTrialState = 'off' | 'shadow' | 'on';

export interface AutoTrialInfo {
  id: string;
  label: string;
  description: string;
}

/** Quante volte la regola valeva, quante avrebbe approvato e quante di queste l'utente aveva rifiutato. */
export interface AutoTrialCounts {
  seen: number;
  would_approve: number;
  user_denied: number;
}

export const AUTO_NUMBER_KEYS = ['max_auto_per_turn', 'max_auto_per_run', 'denials_before_asking', 'timeout_s'] as const;
export type AutoNumberKey = (typeof AUTO_NUMBER_KEYS)[number];

/** 12.5: la sezione `auto_mode` delle impostazioni a runtime. Il catalogo delle classi sta in `status.catalog`. */
export interface AutoModeSettings {
  phase: SettingField<AutoPhase>;
  /** Classe -> `auto` | `ask`; le classi bloccate non sono mai `auto`. */
  classes: SettingField<Record<string, AutoClassMode>>;
  /** Le regole dell'utente, fino a 4.000 caratteri. */
  rules: SettingField<string>;
  trials: SettingField<Record<string, AutoTrialState>>;
  max_auto_per_turn: SettingField<number>;
  max_auto_per_run: SettingField<number>;
  denials_before_asking: SettingField<number>;
  timeout_s: SettingField<number>;
  status: { catalog: AutoClassInfo[]; trials: AutoTrialInfo[] };
  can_store_secrets?: boolean;
}

export interface AutoModeSettingsPatch {
  /** `null` toglie il valore della UI (il campo torna al default). */
  fields?: {
    phase?: AutoPhase | null;
    classes?: Record<string, AutoClassMode> | null;
    rules?: string | null;
    trials?: Record<string, AutoTrialState> | null;
  } & Partial<Record<AutoNumberKey, number | null>>;
}

export const AUTO_RULES_MAX = 4000;

/** 12.6: `GET /v1/security/auto-decisions?hours=`: riepilogo, confronto in fase ombra ed elenco recente. */
export interface AutoDecisionsSummary {
  reviewed: number;
  approved: number;
  denied: number;
  asked: number;
  by_class: Record<string, AutoClassCounts>;
}

/** I conteggi di una classe in `summary.by_class`. */
export interface AutoClassCounts {
  reviewed: number;
  approved: number;
  denied: number;
  asked: number;
}

/** Le richieste a cui ha risposto anche l'utente: tutte in fase ombra, quelle fermate dal revisore nella fase attiva. */
export interface AutoComparison {
  compared: number;
  agree: number;
  /** Il caso pericoloso: il revisore avrebbe approvato ciò che l'utente ha rifiutato. */
  reviewer_approved_user_denied: number;
  reviewer_denied_user_approved: number;
}

/** Una riga di `recent`, come la scrive il backend (`auto_review.decisions`). */
export interface AutoDecisionEvent {
  request_id?: string;
  created_at: string;
  thread_id?: string | null;
  preview?: string | null;
  status?: string;
  model?: string | null;
  model_decision?: string | null;
  rule?: string | null;
  tool_name: string;
  class: string;
  decision: AutoDecision;
  reason: string;
  phase?: AutoPhase;
  /** La decisione dell'utente sulla stessa richiesta (`approved` | `denied`), se l'ha data. */
  user_decision?: string | null;
  trial?: { rule: string; state: AutoTrialState; would: AutoDecision } | null;
}

export interface AutoDecisionsResponse {
  hours?: number;
  summary: AutoDecisionsSummary;
  comparison: AutoComparison;
  recent: AutoDecisionEvent[];
  trials: Record<string, AutoTrialCounts>;
}

export function getAutoDecisions(hours = 168): Promise<AutoDecisionsResponse> {
  return http.get<AutoDecisionsResponse>('/security/auto-decisions', { hours });
}

/** Porta una decisione del backend (`approve`, `approved`, `auto_denied`, ...) a una delle tre; `null` se non la riconosce. */
export function normalizeAutoDecision(value: unknown): AutoDecision | null {
  const text = typeof value === 'string' ? value.toLowerCase().replace(/^auto_/, '') : '';
  if (text.startsWith('approv')) return 'approve';
  if (text.startsWith('den') || text.startsWith('reject') || text.startsWith('refus')) return 'deny';
  if (text.startsWith('ask')) return 'ask';
  return null;
}
