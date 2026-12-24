import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage, ProviderFallback } from '../../api/chat';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { providerRedo, redoWarning } from '../../utils/chatMessages';
import { Chat } from './Chat';

// Una risposta passata al modello locale si può rifare con il provider scelto, dopo aver detto cosa riceverà
vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const note = (reason: ProviderFallback['reason'], from = 'openrouter'): ProviderFallback => ({ from, to: 'llamacpp', reason });
const ask = (id: string): FormattedMessage => ({ id, sender: 'user', content: 'domanda', timestamp: '10:00' });
const reply = (id: string, extra: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id,
  sender: 'assistant',
  content: 'risposta',
  timestamp: '10:01',
  provider: 'openrouter',
  model: 'nuvola',
  fallbacks: [note('label')],
  ...extra,
});

function setup(messages: FormattedMessage[], props: Partial<React.ComponentProps<typeof Chat>> = {}) {
  mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [], default: { provider: 'llamacpp', model: 'x' } }) });
  const onRedoWithProvider = vi.fn();
  render(
    <ThemeProvider>
      <Chat
        currentThreadId="t1"
        messages={messages}
        onSendMessage={vi.fn().mockResolvedValue(undefined)}
        onRedoWithProvider={onRedoWithProvider}
        isLoading={false}
        error={null}
        onClearError={() => {}}
        {...props}
      />
    </ThemeProvider>,
  );
  return { onRedoWithProvider };
}

const redoButton = () => screen.queryByRole('button', { name: 'Rifai con openrouter' });

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

describe('rifare una risposta con il provider scelto', () => {
  it('chiede conferma dicendo cosa riceverà il provider, poi rifà la risposta con il suo modello', async () => {
    const { onRedoWithProvider } = setup([ask('u1'), reply('a1')]);
    fireEvent.click(redoButton()!);
    const dialog = await screen.findByText(/riceverà anche i dati privati della conversazione/);
    expect(dialog.textContent).toContain('i segreti riconosciuti restano esclusi');
    expect(dialog.textContent).toContain('Vale solo per questa risposta.');
    expect(onRedoWithProvider).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Rifai' }));
    await waitFor(() => expect(onRedoWithProvider).toHaveBeenCalledWith('a1', { provider: 'openrouter', model: 'nuvola', grant: ['label'], repeatsTools: false }));
  });

  it('senza la conferma non succede nulla', async () => {
    const { onRedoWithProvider } = setup([ask('u1'), reply('a1')]);
    fireEvent.click(redoButton()!);
    fireEvent.click(await screen.findByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Rifai' })).toBeNull());
    expect(onRedoWithProvider).not.toHaveBeenCalled();
  });

  it('il pulsante è solo sotto l\'ultima risposta, se ha ripiegato, e non con messaggi in coda', () => {
    setup([ask('u1'), reply('a1'), ask('u2'), reply('a2', { fallbacks: null })]);
    expect(redoButton()).toBeNull();
    cleanup();
    setup([ask('u1'), reply('a1')], { queuedMessages: [{ queue_id: 'q1', input: 'x', created_at: '' } as never] });
    expect(redoButton()).toBeNull();
  });
});

describe('cosa si concede', () => {
  it('ogni motivo del ripiego, insieme a quelli già concessi', () => {
    expect(providerRedo(reply('a1', { fallbacks: [note('label'), note('budget')] }))?.grant).toEqual(['label', 'budget']);
    expect(providerRedo(reply('a1', { fallbacks: [{ ...note('budget'), granted: ['label'] }] }))?.grant).toEqual(['label', 'budget']);
    expect(providerRedo(reply('a1', { fallbacks: null }))).toBeNull();
  });

  it('il modello è quello della risposta solo se è di quel provider', () => {
    expect(providerRedo(reply('a1', { provider: 'llamacpp', model: 'locale' }))?.model).toBeUndefined();
  });

  it('avvisa che può ripetere le azioni solo se la risposta ha usato dei tool', () => {
    const step = { step_id: 1, tool_name: 'calendar_create_event', result: { ok: true } };
    const redo = (trace: FormattedMessage['execution_trace']) => redoWarning(providerRedo(reply('a1', { execution_trace: trace }))!);
    expect(redo([step])).toContain('può ripeterle');
    expect(redo([{ ...step, error: 'no' }, { ...step, approval_required: true }])).not.toContain('ripeterle');
    expect(redo(undefined)).not.toContain('ripeterle');
  });

  it('la conferma parla solo di ciò che si concede', () => {
    expect(redoWarning({ provider: 'openrouter', grant: ['budget'] })).toBe('La risposta può superare il tetto di spesa. Vale solo per questa risposta.');
    expect(redoWarning({ provider: 'openrouter', grant: ['label'] })).not.toContain('tetto');
  });
});
