// I blocchi di `show_ui`: quali questa versione sa disegnare, e perché uno schermo non li accetterebbe.
import type { UiBlock, UiChart, UiComponent, UiSurface } from '../api/ui';
import type { ChartSpec } from './chartSpec';

export const UI_VERSION = 1;
const TILES = ['number', 'text', 'progress', 'list', 'chart'];
const TYPES = [...TILES, 'image', 'choice', 'grid'];

/** Falso per una versione o un tipo che questa pagina non conosce: di quel blocco si mostra solo `spoken`. */
export function isKnownBlock(block: UiBlock): boolean {
  if (block.version !== UI_VERSION || !Array.isArray(block.components)) return false;
  return block.components.every(
    (part) => TYPES.includes(part?.type) && (part.type !== 'grid' || part.items?.every((tile) => TILES.includes(tile?.type))),
  );
}

export const TYPE_NAMES: Record<UiComponent['type'], string> = {
  number: 'numero',
  text: 'testo',
  progress: 'avanzamento',
  list: 'elenco',
  chart: 'grafico',
  image: 'immagine',
  choice: 'scelta',
  grid: 'riquadri affiancati',
};
const FIELD_NAMES: Record<string, string> = {
  title: 'titolo',
  heading: 'intestazione',
  label: 'etichetta',
  value: 'valore',
  unit: 'unità',
  note: 'nota',
  text: 'testo',
  item_label: 'voce',
  item_value: 'valore di una voce',
  question: 'domanda',
  option: 'pulsante',
  x: 'etichetta di un punto',
  alt: 'descrizione',
  spoken: 'frase parlata',
};
const KIND_NAMES: Record<UiChart['kind'], string> = { line: 'grafico a linee', bar: 'grafico a barre' };

export interface SurfaceProblems {
  /** Oltre un limite, come "7 voci su 4". */
  over: string[];
  /** Ciò che su quello schermo non c'è. */
  missing: string[];
}

/** Lo schermo ha questo componente? (per un grafico, anche quel tipo di grafico) */
export function supports(surface: UiSurface, part: UiComponent): boolean {
  return surface.types.includes(part.type) && (part.type !== 'chart' || surface.chart_kinds.includes(part.kind));
}

/** Gli stessi controlli del server (`app/ui/blocks.py`), con i limiti che il server dà. */
export function surfaceProblems(block: UiBlock, surface: UiSurface): SurfaceProblems {
  const over: string[] = [];
  const missing = new Set<string>();

  const count = (what: string, found: number, most: number) => {
    if (found > most) over.push(`${found} ${what} su ${most}`);
  };
  const text = (field: string, value: string | undefined) => {
    const most = surface.chars[field];
    const length = [...(value ?? '')].length;
    if (length > most) over.push(`${FIELD_NAMES[field]} di ${length} caratteri su ${most}`);
  };
  const check = (part: UiComponent) => {
    if (!supports(surface, part)) {
      missing.add(part.type === 'chart' && surface.types.includes('chart') ? KIND_NAMES[part.kind] : TYPE_NAMES[part.type]);
      return;
    }
    switch (part.type) {
      case 'number':
        text('value', part.value);
        text('label', part.label);
        text('unit', part.unit);
        text('note', part.note);
        break;
      case 'text':
        text('heading', part.heading);
        text('text', part.text);
        count('righe', part.text.split('\n').length, surface.text_lines);
        break;
      case 'progress':
        text('label', part.label);
        text('unit', part.unit);
        break;
      case 'list':
        text('heading', part.heading);
        count('voci', part.items.length, surface.list_items);
        for (const item of part.items) {
          text('item_label', item.label);
          text('item_value', item.value);
          text('note', item.note);
        }
        break;
      case 'chart':
        text('label', part.label);
        text('unit', part.unit);
        count('punti', part.points.length, surface.points);
        part.points.forEach((p) => text('x', p.x));
        break;
      case 'image':
        text('alt', part.alt);
        break;
      case 'choice':
        text('question', part.question);
        count('pulsanti', part.options.length, surface.choices);
        part.options.forEach((o) => text('option', o.label));
        break;
      case 'grid':
        count('riquadri', part.items.length, surface.grid_items);
        part.items.forEach(check);
        break;
    }
  };

  text('title', block.title);
  text('spoken', block.spoken);
  count('componenti', block.components.length, surface.components);
  block.components.forEach(check);
  return { over: [...new Set(over)], missing: [...missing] };
}

/** Il grafico di un blocco per i grafici delle risposte; i punti senza valore non si disegnano, e si dice. */
export function chartSpecOf(chart: UiChart): { spec: ChartSpec; notes: string[] } | null {
  const points = chart.points.filter((p): p is { x: string; y: number } => p.y !== null);
  if (points.length === 0) return null;
  const skipped = chart.points.length - points.length;
  return {
    spec: {
      type: chart.kind,
      title: chart.label,
      xLabel: '',
      yLabel: '',
      unit: chart.unit ?? '',
      labels: points.map((p) => p.x),
      series: [{ name: chart.label, values: points.map((p) => p.y) }],
      points: [],
    },
    notes: skipped ? [`Senza valore: ${chart.points.filter((p) => p.y === null).map((p) => p.x).join(', ')}.`] : [],
  };
}
