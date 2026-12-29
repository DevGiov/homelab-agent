// Interfacce descritte dal modello con `show_ui` (docs/mobile/M1_SHOW_UI_CONTRACT.md): il formato del blocco e i limiti
// degli schermi. Il server controlla e salva, qui si disegna.
import { http } from './http';

export type UiTone = 'neutral' | 'good' | 'warning' | 'bad';

export interface UiNumber {
  type: 'number';
  value: string;
  label: string;
  unit?: string;
  note?: string;
  tone?: UiTone;
}

export interface UiText {
  type: 'text';
  /** Testo semplice: niente Markdown, niente HTML. */
  text: string;
  heading?: string;
}

export interface UiProgress {
  type: 'progress';
  label: string;
  value: number;
  max: number;
  unit?: string;
  tone?: UiTone;
}

export interface UiList {
  type: 'list';
  heading?: string;
  items: { label: string; value?: string; note?: string }[];
}

export interface UiChart {
  type: 'chart';
  kind: 'line' | 'bar';
  label: string;
  unit?: string;
  points: { x: string; y: number | null }[];
}

export interface UiImage {
  type: 'image';
  artifact_id: string;
  alt: string;
}

export interface UiChoice {
  type: 'choice';
  question?: string;
  options: { id: string; label: string }[];
}

export type UiTile = UiNumber | UiText | UiProgress | UiList | UiChart;

export interface UiGrid {
  type: 'grid';
  items: UiTile[];
}

export type UiComponent = UiTile | UiImage | UiChoice | UiGrid;

export interface UiBlock {
  id: string;
  version: number;
  /** Lo schermo per cui il server l'ha controllato. */
  surface: string;
  title?: string;
  /** La stessa cosa in una o due frasi: la descrizione per chi non guarda. */
  spoken: string;
  components: UiComponent[];
}

/** Il pulsante scelto: al server vanno solo questi id, il testo lo prende lui dal blocco. */
export interface UiChoiceRef {
  block_id: string;
  option_id: string;
}

/** I limiti di uno schermo (`backend/app/ui/surfaces.py`). */
export interface UiSurface {
  name: string;
  types: string[];
  components: number;
  list_items: number;
  choices: number;
  grid_items: number;
  points: number;
  chart_kinds: string[];
  text_lines: number;
  chars: Record<string, number>;
}

export type UiSurfaces = Record<string, UiSurface>;

let cached: Promise<UiSurfaces> | null = null;

/** I limiti, chiesti una volta sola; dopo un errore si richiedono. */
export function getUiSurfaces(): Promise<UiSurfaces> {
  if (!cached) {
    cached = http.get<UiSurfaces>('/ui/surfaces');
    cached.catch(() => {
      cached = null;
    });
  }
  return cached;
}

/** Per i test. */
export function resetUiSurfaces(): void {
  cached = null;
}
