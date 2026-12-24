import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { ReasoningPhase, ReasoningUsed } from '../../utils/reasoning';
import { reasoningLabel, reasoningRows, shortReasoningLabel } from '../../utils/reasoning';
import { MessageMeta } from './MessageMeta';

const used = (phases: ReasoningPhase[], extra: Partial<ReasoningUsed> = {}): ReasoningUsed => ({
  choice: 'auto',
  difficulty: null,
  phases,
  ...extra,
});
const select = (level: ReasoningPhase['level']): ReasoningPhase => ({ phase: 'select', level });
const answer = (level: ReasoningPhase['level']): ReasoningPhase => ({ phase: 'answer', level });

const renderMeta = (reasoning?: ReasoningUsed, sender: FormattedMessage['sender'] = 'assistant') =>
  render(
    <MessageMeta
      message={{ id: 'a1', sender, content: 'risposta', timestamp: '10:00', metrics: { reasoning } }}
      showPaused={false}
      isLoading={false}
      copied={false}
      onCopy={() => {}}
    />
  );

afterEach(cleanup);

describe('reasoningLabel', () => {
  it.each([
    ['risposta diretta', used([answer('low')]), 'Ragionamento basso'],
    ['risposta più alta della scelta', used([select('low'), answer('medium')]), 'basso → medio'],
    ['risposta allo stesso livello', used([select('medium'), answer('medium')]), 'Ragionamento medio'],
    ['risposta più bassa della scelta', used([select('high'), answer('medium')]), 'Ragionamento medio'],
    ['solo il piano', used([{ phase: 'plan', level: 'high' }]), 'Ragionamento alto'],
    ['turno sospeso: solo la scelta', used([select('low')]), 'Ragionamento basso'],
    ['spento ma ragiona sempre', used([answer('min')], { choice: 'off' }), 'minimo: questo modello ragiona sempre'],
    ['il minimo del servizio', used([answer('min')]), 'Ragionamento minimo'],
    ['deciso dal servizio', used([select('default'), answer('default')]), 'Ragionamento predefinito'],
    ['spento ma il servizio ragiona', used([answer('default')], { choice: 'off' }), 'predefinito: qui non si spegne'],
    ['fuori scala, niente freccia', used([select('default'), answer('medium')]), 'Ragionamento medio'],
    ['spento', used([select('off'), answer('off')], { choice: 'off' }), null],
    ['nessuna chiamata', used([]), null],
    ['messaggio vecchio', undefined, null],
  ])('%s', (_name, value, expected) => {
    expect(reasoningLabel(value)).toBe(expected);
  });
});

describe('MessageMeta — chip del ragionamento', () => {
  it('su un telefono il chip è corto e la frase intera sta nei dettagli', () => {
    const value = used([answer('min')], { choice: 'off' });
    renderMeta(value);
    const chip = screen.getByRole('button', { name: 'Ragionamento: minimo: questo modello ragiona sempre' });
    expect([...chip.querySelectorAll('span')].map((s) => [s.className, s.textContent])).toEqual([
      ['sm:hidden', 'minimo'],
      ['hidden sm:inline', 'minimo: questo modello ragiona sempre'],
    ]);
    expect(reasoningRows(value)).toContainEqual(['Nota', 'questo modello ragiona sempre']);
    expect(shortReasoningLabel('Ragionamento basso')).toBe('basso');
    expect(shortReasoningLabel('basso → medio')).toBe('basso→medio');
  });

  it('apre i dettagli con le fasi, la difficoltà e la scelta', () => {
    renderMeta(
      used(
        [
          { phase: 'answer', level: 'medium', tokens: 1234 },
          { phase: 'select', level: 'medium', first: 'low', tokens: 0 },
        ],
        { choice: 'high', difficulty: 'hard' }
      )
    );
    const chip = screen.getByRole('button', { name: 'Ragionamento medio' });
    expect(screen.queryByLabelText('Dettagli del ragionamento')).toBeNull();
    fireEvent.click(chip);
    expect(chip.getAttribute('aria-expanded')).toBe('true');
    const rows = [...screen.getByLabelText('Dettagli del ragionamento').children].map((e) => e.textContent);
    expect(rows).toEqual([
      'Scelta dei tool', "medio (all'inizio basso)",
      'Risposta', `medio · ${(1234).toLocaleString('it-IT')} token di ragionamento`,
      'Difficoltà stimata', 'difficile',
      'La tua scelta', 'Alto',
    ]);
    fireEvent.click(chip);
    expect(screen.queryByLabelText('Dettagli del ragionamento')).toBeNull();
  });

  it('senza ragionamento, per un messaggio vecchio o dell’utente non c’è il chip', () => {
    for (const [reasoning, sender] of [[undefined, 'assistant'], [used([answer('off')]), 'assistant'], [used([answer('low')]), 'user']] as const) {
      renderMeta(reasoning, sender);
      expect(screen.queryByTitle('Come ha ragionato il modello')).toBeNull();
      cleanup();
    }
  });
});
