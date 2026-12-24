// Connettori e cose della casa (backend: docs/home/HOME_DESIGN.md, sezione 5).
import { http } from './http';

export type ThingLevel = 'free' | 'confirm' | 'private' | 'protected';

export interface Connector {
  id: string;
  name: string;
  /** Il tipo dell'integrazione che ne tiene indirizzo e credenziali (Automazioni, «Integrazioni & Servizi»). */
  integration: string;
  configured: boolean;
  /** Quante cose sono in tabella. */
  things: number;
}

export interface ConnectorTest {
  ok: boolean;
  error: string | null;
  resources: number;
  areas: number;
  latency_ms: number;
}

export type ActionValue =
  | { type: 'number'; min: number; max: number; unit: string }
  | { type: 'choice'; options: string[] };

export interface ThingAction {
  id: string;
  label: string;
  value: ActionValue | null;
}

export interface ThingSetting {
  level: ThingLevel;
  actions: string[];
  origin: 'proposed' | 'user';
}

export type ThingStatus = 'off' | 'ok' | 'changed' | 'missing' | 'unknown';

export interface Thing {
  id: string;
  name: string;
  area: string | null;
  kind: string;
  /** `null` se il servizio non risponde. */
  kind_label: string | null;
  state: string | null;
  available: boolean;
  actions: ThingAction[];
  proposed: ThingLevel;
  /** `null`: spenta. */
  setting: ThingSetting | null;
  effective_level: ThingLevel | null;
  members: string[];
  opaque: boolean;
  status: ThingStatus;
  /** L'id in tabella che era questa stessa cosa, se è stata rinominata. */
  renamed_from: string | null;
}

export interface ThingsView {
  reachable: boolean;
  error: string | null;
  resources: Thing[];
}

/** `level: null` toglie la cosa dalla tabella; `actions` assente: tutte quelle offerte adesso; `[]`: si legge soltanto. */
export interface ThingChange {
  id: string;
  level: ThingLevel | null;
  actions?: string[];
}

const path = (connectorId: string) => `/connectors/${encodeURIComponent(connectorId)}`;

export function listConnectors(): Promise<Connector[]> {
  return http.get('/connectors');
}

export function testConnector(connectorId: string): Promise<ConnectorTest> {
  return http.post(`${path(connectorId)}/test`);
}

export function getThings(connectorId: string): Promise<ThingsView> {
  return http.get(`${path(connectorId)}/things`);
}

/** Tutte le modifiche o nessuna. Un 409 `confirm_required` si rimanda con `confirm: true` dopo averlo chiesto. */
export function putThings(connectorId: string, changes: ThingChange[], confirm = false): Promise<ThingsView> {
  return http.put(`${path(connectorId)}/things`, { changes, ...(confirm && { confirm: true }) });
}
