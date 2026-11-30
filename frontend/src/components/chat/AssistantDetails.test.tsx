import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import { AssistantDetails } from './AssistantDetails';

const message = (extra: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id: 'a1',
  sender: 'assistant',
  content: 'risposta',
  timestamp: '10:00',
  ...extra,
});

const renderDetails = (msg: FormattedMessage) =>
  render(<AssistantDetails message={msg} threadId="t1" isLoading={false} onExecutePlan={() => {}} />);

afterEach(cleanup);

describe('AssistantDetails — avvisi di ripiego', () => {
  it('mostra un avviso per ogni ripiego, col testo del motivo', () => {
    renderDetails(
      message({
        fallbacks: [
          { from: 'cloud', to: 'local', reason: 'budget' },
          { from: 'cloud', to: 'local', reason: 'label' },
        ],
      })
    );
    const list = screen.getByRole('list', { name: 'Avvisi sul modello usato' });
    const items = within(list).getAllByRole('listitem');
    expect(items.map((i) => i.textContent)).toEqual([
      'Tetto di spesa raggiunto: risposta da local invece di cloud.',
      'Dati non ammessi su cloud: questo passo è andato a local.',
    ]);
  });

  it('senza ripieghi non mostra nulla', () => {
    renderDetails(message({ fallbacks: null }));
    expect(screen.queryByRole('list')).toBeNull();
  });
});

describe('AssistantDetails — ricordi esclusi (SENSITIVITY_DESIGN 9.7)', () => {
  const withheld = { count: 3, relevant: 2, labels: ['private'], local_provider: 'llamacpp' };

  it('avvisa dei ricordi pertinenti esclusi e rigenera in locale', () => {
    const onAnswerLocally = vi.fn();
    render(
      <AssistantDetails message={message({ memory_withheld: withheld })} threadId="t1" isLoading={false} onExecutePlan={() => {}} onAnswerLocally={onAnswerLocally} />
    );
    expect(screen.getByTestId('memory-withheld').textContent).toContain('2 ricordi pertinenti sono rimasti fuori');
    fireEvent.click(screen.getByRole('button', { name: 'Rispondi in locale' }));
    expect(onAnswerLocally).toHaveBeenCalledTimes(1);
  });

  it('senza ricordi pertinenti esclusi non mostra nulla', () => {
    renderDetails(message({ memory_withheld: { ...withheld, relevant: 0 } }));
    expect(screen.queryByTestId('memory-withheld')).toBeNull();
  });

  it('senza azione (coda non vuota) mostra l\'avviso ma non il pulsante', () => {
    renderDetails(message({ memory_withheld: withheld }));
    expect(screen.getByTestId('memory-withheld')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Rispondi in locale' })).toBeNull();
  });
});
