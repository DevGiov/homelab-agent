// Impostazioni modificabili dalla Web UI (backend: docs/settings/RUNTIME_SETTINGS_DESIGN.md, sezioni 4 e 5): canali e Telegram.
import type { DelegationMode } from './chat';
import { http } from './http';

/** Da dove viene il valore di un campo: `env` è il `.env`, `ui` un valore salvato dalla UI. */
export type SettingSource = 'env' | 'ui' | 'default';

export interface SettingField<T> {
  value: T;
  source: SettingSource;
}

/** Una credenziale non torna mai: solo se c'è e da dove viene. */
export interface SecretStatus {
  set: boolean;
  source: 'env' | 'ui' | null;
}

/** Livelli che un canale può ricevere senza conferma: `private` non si concede mai. */
export type ChannelClearance = 'public' | 'internal';

export interface TelegramStatus {
  /** Il ciclo di polling è attivo. */
  running: boolean;
  /** Ultimo errore della Bot API, già ripulito. */
  last_error: string | null;
  /** Messaggi scartati, per tipo. */
  ignored: Record<string, number>;
}

export interface TelegramSettings {
  enabled: SettingField<boolean>;
  allowed_users: SettingField<number[]>;
  clearance: SettingField<ChannelClearance>;
  /** A una nota vocale la risposta arriva anche a voce. */
  voice_replies: SettingField<boolean>;
  secrets: { bot_token: SecretStatus };
  status: TelegramStatus;
}

export interface ChannelSettings {
  web_ui_url: SettingField<string>;
  reply_timeout_seconds: SettingField<number>;
  telegram: TelegramSettings;
  /** Falso senza `API_SECRET_KEY`: nessuna credenziale si può salvare dalla UI. */
  can_store_secrets: boolean;
}

/** `null` toglie il valore della UI: il campo (o la credenziale) torna al `.env`. */
export interface ChannelSettingsPatch {
  fields?: { web_ui_url?: string | null; reply_timeout_seconds?: number | null };
  telegram?: {
    fields?: { enabled?: boolean | null; allowed_users?: number[] | null; clearance?: ChannelClearance | null; voice_replies?: boolean | null };
    secrets?: { bot_token?: string | null };
  };
  /** Per alzare il livello o aggiungere un utente: senza, il backend risponde 409 `confirm_required`. */
  confirm?: boolean;
}

export interface TelegramTestResult {
  ok: boolean;
  bot_username: string | null;
  error: string | null;
}

export function getChannelSettings(): Promise<ChannelSettings> {
  return http.get('/settings/channels');
}

export function patchChannelSettings(patch: ChannelSettingsPatch): Promise<ChannelSettings> {
  return http.patch('/settings/channels', patch);
}

/** Toglie ogni valore della UI dei canali: tutto torna al `.env`. */
export function resetChannelSettings(): Promise<ChannelSettings> {
  return http.post('/settings/channels/reset');
}

/** Prova il bot con il token salvato o, con `draftToken`, con quello della bozza senza salvarlo. */
export function testTelegramBot(draftToken?: string): Promise<TelegramTestResult> {
  return http.post('/settings/channels/telegram/test', draftToken ? { secrets: { bot_token: draftToken } } : undefined);
}

// --- Sezioni generiche: `tasks`, `executors`, `search` e `auto_mode` (stesse route `/settings/{section}`) ---

/** Le impostazioni dei task del nostro ciclo. */
export interface TaskSettings {
  /** Quando un messaggio diventa un task, per canale (W16). */
  delegation_web: SettingField<DelegationMode>;
  delegation_telegram: SettingField<DelegationMode>;
  delegation_other: SettingField<DelegationMode>;
  cloud_parallel: SettingField<number>;
  can_store_secrets: boolean;
}

export interface TaskSettingsPatch {
  fields?: {
    delegation_web?: DelegationMode | null;
    delegation_telegram?: DelegationMode | null;
    delegation_other?: DelegationMode | null;
    cloud_parallel?: number | null;
  };
}

export const EXECUTOR_LIMIT_KEYS = ['max_parallel_total', 'max_parallel_per_cli', 'max_jobs_per_day_per_cli', 'max_minutes_per_job'] as const;
export type ExecutorLimitKey = (typeof EXECUTOR_LIMIT_KEYS)[number];
export type ExecutorLimits = Record<ExecutorLimitKey, number>;

/** Lo stato del runner letto dal backend (`GET /info`, timeout 3 s). */
export interface RunnerStatus {
  reachable: boolean;
  error: string | null;
  limits?: Partial<ExecutorLimits>;
}

export interface ExecutorSettings {
  enabled: SettingField<boolean>;
  runner_url: SettingField<string>;
  /** Le CLI del runner spente; le altre sono accese. */
  disabled_clis: SettingField<string[]>;
  /** I repository il cui ramo si pubblica da solo alla fine di un lavoro. */
  approved_repos: SettingField<string[]>;
  max_parallel_total: SettingField<number>;
  max_parallel_per_cli: SettingField<number>;
  max_jobs_per_day_per_cli: SettingField<number>;
  max_minutes_per_job: SettingField<number>;
  secrets: { runner_token: SecretStatus };
  status: { runner: RunnerStatus };
  can_store_secrets: boolean;
}

export interface ExecutorSettingsPatch {
  fields?: Partial<Record<'enabled' | 'runner_url' | 'disabled_clis' | 'approved_repos' | ExecutorLimitKey, boolean | string | number | string[] | null>>;
  secrets?: { runner_token?: string | null };
}

/** Il consumo del mese di Brave (sezione `search`): richieste fatte, spesa stimata e budget, in dollari. */
export interface SearchUsage {
  month: string;
  requests: number;
  spend_usd: number;
  budget_usd: number;
  /** La prossima richiesta supererebbe il budget: Brave viene saltato fino al mese dopo. */
  exhausted: boolean;
}

export const SEARCH_NUMBER_KEYS = ['monthly_budget_usd', 'price_per_1000_usd', 'max_requests_per_second'] as const;
export type SearchNumberKey = (typeof SEARCH_NUMBER_KEYS)[number];

/** La sezione `search`: Brave Search API, con la chiave in sola scrittura, e SearXNG. */
export interface SearchSettings {
  enabled: SettingField<boolean>;
  monthly_budget_usd: SettingField<number>;
  price_per_1000_usd: SettingField<number>;
  max_requests_per_second: SettingField<number>;
  secrets: { brave_api_key: SecretStatus };
  /** Vuoto = SearXNG spento. Un altro indirizzo non vuoto vuole conferma: riceve il testo delle ricerche. */
  searxng_url: SettingField<string>;
  searxng_engines: SettingField<string[]>;
  primary_lang: SettingField<string>;
  fallback_lang: SettingField<string>;
  /** `searxng_reachable` è `null` con SearXNG spento. */
  status: { usage: SearchUsage; problem: string | null; searxng_reachable: boolean | null };
  can_store_secrets: boolean;
}

export interface SearchSettingsPatch {
  fields?: Partial<Record<'enabled' | SearchNumberKey | 'searxng_url' | 'searxng_engines' | 'primary_lang' | 'fallback_lang', boolean | number | string | string[] | null>>;
  secrets?: { brave_api_key?: string | null };
}

export type InterleavedThinking = 'auto' | 'on' | 'off';

/** La sezione `agent`: i limiti dell'agent loop, il pensiero tra i passi e il watchdog dei modelli. */
export interface AgentSettings {
  observation_limit: SettingField<number>;
  truncation_limit: SettingField<number>;
  interleaved_thinking: SettingField<InterleavedThinking>;
  watchdog_url: SettingField<string>;
  /** `watchdog_reachable` è `null` senza un indirizzo. */
  status: { watchdog_reachable: boolean | null };
}

/** La sezione `system`: metriche e automazioni programmate. */
export interface SystemSettings {
  /** 0 = spento. */
  metrics_sample_interval_s: SettingField<number>;
  /** Abbassarlo vuole conferma: le metriche più vecchie si cancellano. */
  metrics_retention_days: SettingField<number>;
  automation_scheduler: SettingField<boolean>;
  status: { sampler_running: boolean; scheduler_running: boolean };
}

/** La sezione `memory` (W23): il riassunto della conversazione si aggiorna da solo, e a che quota della finestra del modello. */
export interface MemorySettings {
  autocompact: SettingField<boolean>;
  /** Quota della finestra del modello, 0,5-0,95. */
  autocompact_threshold: SettingField<number>;
  can_store_secrets: boolean;
}

export const MEMORY_THRESHOLD_MIN = 0.5;
export const MEMORY_THRESHOLD_MAX = 0.95;

export interface MemorySettingsPatch {
  fields?: { autocompact?: boolean | null; autocompact_threshold?: number | null };
}

/** Chi ascolta o chi legge: un modello del provider locale, o un server a parte (`LISTEN_URL` e `SPEECH_URL` nel `.env`). */
export type VoiceEngine = 'model' | 'server';

/** La sezione `voice`: chi ascolta, chi legge e in che lingua. Un testo vuoto vale "predefinito". */
export interface VoiceSettings {
  listen_engine: SettingField<VoiceEngine>;
  listen_model: SettingField<string>;
  speech_engine: SettingField<VoiceEngine>;
  speech_model: SettingField<string>;
  voice_name: SettingField<string>;
  server_voice: SettingField<string>;
  language: SettingField<string>;
  /** Nella chiamata: millisecondi di silenzio dopo i quali la frase è finita. */
  call_pause_ms: SettingField<number>;
  /** Le parole che un riconoscitore sbaglia, separate da virgole. */
  vocabulary: SettingField<string>;
  /** Il modello controlla ciò che si è sentito prima di usarlo. */
  check_heard: SettingField<'on' | 'off'>;
  /** L'audio delle chiamate si conserva per un giorno. */
  keep_call_audio: SettingField<'on' | 'off'>;
  status: {
    provider: string;
    server_configured: boolean;
    server_reachable: boolean;
    server_voices: string[];
    listen_server_configured: boolean;
    listen_server_reachable: boolean;
  };
}

/** La sezione `models`: il modello di ogni compito di servizio (un campo per ruolo); vuoto = quello della conversazione. */
export type RoleModelSettings = Record<string, SettingField<string>> & {
  status: { provider: string; roles: Array<{ role: string; description: string }> };
};

/** La sezione `assistant`: come si chiama l'assistente e che carattere ha. Entrano in ogni prompt, anche verso il cloud. */
export interface AssistantSettings {
  /** Vuoto = nessun nome. */
  name: SettingField<string>;
  persona: SettingField<string>;
}

export const ASSISTANT_NAME_MAX = 40;
export const ASSISTANT_PERSONA_MAX = 600;

export type SettingsSectionName = 'assistant' | 'tasks' | 'executors' | 'search' | 'auto_mode' | 'memory' | 'voice' | 'models' | 'agent' | 'system' | 'metamcp';

export const getSection = <T>(section: SettingsSectionName): Promise<T> => http.get(`/settings/${section}`);
export const patchSection = <T>(section: SettingsSectionName, patch: object): Promise<T> => http.patch(`/settings/${section}`, patch);
export const resetSection = <T>(section: SettingsSectionName): Promise<T> => http.post(`/settings/${section}/reset`);

/** La sezione `metamcp`: indirizzo e chiave del server MCP predefinito. */
export interface DefaultMcpSettings {
  /** Vuoto = nessun server predefinito. Un altro indirizzo non vuoto vuole conferma, e la chiave va scritta di nuovo. */
  url: SettingField<string>;
  secrets: { api_key: SecretStatus };
  /** `ok` è `null` senza un indirizzo; `key_withheld`: la chiave del .env non parte verso questo indirizzo. */
  status: { ok: boolean | null; tool_count: number; error: string | null; key_withheld: boolean };
  can_store_secrets: boolean;
}

export interface DefaultMcpDraft {
  fields?: { url?: string | null };
  secrets?: { api_key?: string | null };
}

export interface DefaultMcpTest {
  ok: boolean;
  tools: number | null;
  error: string | null;
}

/** Prova indirizzo e chiave della bozza, senza salvarli. */
export function testDefaultMcpServer(draft: DefaultMcpDraft): Promise<DefaultMcpTest> {
  return http.post('/settings/metamcp/test', draft);
}
