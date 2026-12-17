import { http } from './http';

/** Velocità dalle chiamate con i tempi di llama.cpp: null se nella finestra non ce ne sono. */
export interface LlmSpeeds {
  /** Token del prompt elaborati al secondo, esclusi quelli riusati dalla cache. */
  prompt_tok_s: number | null;
  gen_tok_s: number | null;
  cache_hit_pct: number | null;
}

export type TurnStatus = 'ok' | 'error' | 'stopped';
export type TurnSource = 'chat' | 'automation';

/** Chiamate andate al modello locale invece che al provider scelto, per motivo: `label` (dati non ammessi) o `budget` (tetto di spesa). */
export type FallbackCounts = Partial<Record<'label' | 'budget', number>>;

export interface ModelStats extends LlmSpeeds {
  /** "?" per le chiamate registrate prima dei provider. */
  provider: string;
  model: string;
  calls: number;
  errors: number;
  p50_ms: number | null;
  completion_tokens: number;
  cost_usd: number;
}

export interface RoleStats {
  /** Scopo della chiamata (backend: app/llm/roles.py); "?" se non registrato. */
  role: string;
  calls: number;
  errors: number;
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  /** Token di ragionamento: dichiarati dal server o stimati dalla quota di testo del ragionamento. */
  reasoning_tokens: number;
  p50_ms: number | null;
  cost_usd: number;
  fallbacks: FallbackCounts;
  /** Chiamate per controllo di ragionamento inviato al server (`low`, `budget:8192`, `off`; `-` senza dato). */
  efforts: Record<string, number>;
}

export interface ToolStats {
  tool: string;
  calls: number;
  errors: number;
  avg_ms: number | null;
  p95_ms: number | null;
}

export interface ServiceHealth {
  service: string;
  samples: number;
  uptime_pct: number;
  /** Esito dell'ultimo campione. */
  ok: boolean;
  last_error: string | null;
  last_checked: string;
  avg_latency_ms: number | null;
}

export interface MetricsSummary {
  window_hours: number;
  turns: {
    total: number;
    by_status: Partial<Record<TurnStatus, number>>;
    by_source: Partial<Record<TurnSource, number>>;
    p50_ms: number | null;
    p95_ms: number | null;
    max_ms: number | null;
    tool_calls: number;
    tool_errors: number;
  };
  llm: LlmSpeeds & {
    calls: number;
    errors: number;
    prompt_tokens: number;
    cached_tokens: number;
    completion_tokens: number;
    cost_usd: number;
    fallbacks: FallbackCounts;
  };
  models: ModelStats[];
  roles: RoleStats[];
  tools: ToolStats[];
  health: ServiceHealth[];
}

export interface MetricsPoint extends LlmSpeeds {
  start: string;
  turns: number;
  errors: number;
  stopped: number;
  p50_ms: number | null;
  tool_errors: number;
  llm_calls: number;
  cost_usd: number;
}

export interface HealthPoint {
  /** null: nessun campione nell'intervallo. */
  uptime_pct: number | null;
  avg_latency_ms: number | null;
}

export interface MetricsTimeseries {
  window_hours: number;
  bucket_minutes: number;
  points: MetricsPoint[];
  health: Record<string, HealthPoint[]>;
}

export interface TurnRecord {
  id: number;
  ts: string;
  turn_key: string;
  source: TurnSource;
  /** Modalità del grafo per la chat, id dell'automazione per le run. */
  mode: string | null;
  model: string | null;
  status: TurnStatus;
  duration_ms: number;
  llm_ms: number;
  llm_calls: number;
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  tool_calls: number;
  tool_errors: number;
  error: string | null;
}

export function getMetricsSummary(hours: number): Promise<MetricsSummary> {
  return http.get('/metrics/summary', { hours });
}

export function getMetricsTimeseries(hours: number, buckets: number): Promise<MetricsTimeseries> {
  return http.get('/metrics/timeseries', { hours, buckets });
}

export function listTurns(limit: number, source?: TurnSource): Promise<TurnRecord[]> {
  return http.get('/metrics/turns', { limit, source });
}
