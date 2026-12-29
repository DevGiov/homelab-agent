import { describe, expect, it } from 'vitest';
import type { UiBlock, UiSurface } from '../api/ui';
import { chartSpecOf, isKnownBlock, surfaceProblems } from './uiBlocks';
import { chosenAnswers, chosenOptions } from './chatMessages';

export const WATCH: UiSurface = {
  name: 'watch',
  types: ['number', 'text', 'progress', 'list', 'chart', 'choice'],
  components: 3,
  list_items: 4,
  choices: 3,
  grid_items: 0,
  points: 24,
  chart_kinds: ['line'],
  text_lines: 3,
  chars: { title: 24, heading: 24, label: 24, value: 8, unit: 6, note: 32, text: 90, item_label: 24, item_value: 10, question: 40, option: 16, x: 8, alt: 80, spoken: 240 },
};

const block = (components: any[], extra: object = {}): UiBlock => ({ id: 'ui_1', version: 1, surface: 'web', spoken: 'Dati.', components, ...extra });
const list = (n: number) => ({ type: 'list', items: Array.from({ length: n }, (_, i) => ({ label: `voce ${i}` })) });

describe('limiti di uno schermo', () => {
  it('dice quanto si è oltre, per voci, pulsanti, componenti, testi e righe', () => {
    const problems = surfaceProblems(
      block(
        [
          list(7),
          { type: 'text', text: 'a\nb\nc\nd' },
          { type: 'number', value: '123456789', label: 'x' },
          { type: 'choice', options: ['a', 'b', 'c', 'd'].map((id) => ({ id, label: id })) },
        ],
        { title: 'x'.repeat(30) },
      ),
      WATCH,
    );
    expect(problems.over).toEqual([
      'titolo di 30 caratteri su 24',
      '4 componenti su 3',
      '7 voci su 4',
      '4 righe su 3',
      'valore di 9 caratteri su 8',
      '4 pulsanti su 3',
    ]);
    expect(problems.missing).toEqual([]);
  });

  it('dice ciò che sullo schermo non c’è, anche un tipo di grafico', () => {
    const problems = surfaceProblems(
      block([
        { type: 'image', artifact_id: 'art_1', alt: 'a' },
        { type: 'grid', items: [list(1)] },
        { type: 'chart', kind: 'bar', label: 'l', points: [{ x: 'a', y: 1 }] },
      ]),
      WATCH,
    );
    expect(problems.missing).toEqual(['immagine', 'riquadri affiancati', 'grafico a barre']);
    expect(problems.over).toEqual([]);
  });

  it('dentro i limiti non segnala niente', () => {
    expect(surfaceProblems(block([list(4)]), WATCH)).toEqual({ over: [], missing: [] });
  });
});

describe('blocchi', () => {
  it('una versione o un tipo sconosciuto non si disegnano, nemmeno dentro un riquadro', () => {
    expect(isKnownBlock(block([list(1)]))).toBe(true);
    expect(isKnownBlock(block([list(1)], { version: 2 }))).toBe(false);
    expect(isKnownBlock(block([{ type: 'html', value: '<b>' }]))).toBe(false);
    expect(isKnownBlock(block([{ type: 'grid', items: [{ type: 'choice', options: [] }] }]))).toBe(false);
  });

  it('un punto senza valore non diventa zero', () => {
    const drawn = chartSpecOf({ type: 'chart', kind: 'line', label: 'P', unit: 'W', points: [{ x: 'lun', y: 2 }, { x: 'mar', y: null }] });
    expect(drawn?.spec.labels).toEqual(['lun']);
    expect(drawn?.spec.series).toEqual([{ name: 'P', values: [2] }]);
    expect(drawn?.notes).toEqual(['Senza valore: mar.']);
    expect(chartSpecOf({ type: 'chart', kind: 'line', label: 'P', points: [{ x: 'a', y: null }] })).toBeNull();
  });

  it('le scelte e le loro risposte si leggono dai messaggi dell’utente', () => {
    const messages: any[] = [
      { id: 'u1', sender: 'user' },
      { id: 'a1', sender: 'assistant' },
      { id: 'u2', sender: 'user', chosen: true, ui_choice: { block_id: 'ui_1', option_id: 'si' } },
      { id: 'a2', sender: 'assistant' },
      { id: 'u3', sender: 'user' },
      { id: 'a3', sender: 'assistant' },
    ];
    expect([...chosenOptions(messages)]).toEqual([['ui_1', 'si']]);
    expect([...chosenAnswers(messages)]).toEqual(['a2']);
  });
});
