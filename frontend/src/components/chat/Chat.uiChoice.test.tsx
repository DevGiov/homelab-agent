import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { UiBlock } from '../../api/ui';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const BLOCK: UiBlock = { id: 'ui_1', version: 1, surface: 'web', spoken: 'Scegli.', components: [{ type: 'choice', options: [{ id: 'si', label: 'Spegni' }] }] };
const ASKED: FormattedMessage[] = [
  { id: 'u1', sender: 'user', content: 'luci', timestamp: '' },
  { id: 'a1', sender: 'assistant', content: 'Testo della risposta', timestamp: '', ui_blocks: [BLOCK] },
];
const ANSWERED: FormattedMessage[] = [
  ...ASKED,
  { id: 'u2', sender: 'user', content: 'Spegni', timestamp: '', chosen: true, ui_choice: { block_id: 'ui_1', option_id: 'si' } },
  { id: 'a2', sender: 'assistant', content: 'Spente.', timestamp: '' },
];

function setup(messages: FormattedMessage[], extra: object = {}) {
  mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [], default: null }) });
  const onSendMessage = vi.fn().mockResolvedValue(undefined);
  render(
    <ThemeProvider>
      <Chat currentThreadId="t1" messages={messages} onSendMessage={onSendMessage} isLoading={false} error={null} onClearError={() => {}}
        onRegenerate={vi.fn()} onEditPrompt={vi.fn()} {...extra} />
    </ThemeProvider>,
  );
  return { onSendMessage };
}

const button = () => screen.getByRole('button', { name: 'Spegni' });

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('Chat: i pulsanti di show_ui', () => {
  it('il blocco sta sopra il testo, e un tocco parte come un messaggio con gli id', async () => {
    const { onSendMessage } = setup(ASKED);
    const text = await screen.findByText('Testo della risposta');
    expect(button().compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(button());
    await waitFor(() => expect(onSendMessage).toHaveBeenCalled());
    expect(onSendMessage.mock.calls[0][0]).toBe('Spegni');
    expect(onSendMessage.mock.calls[0][1]).toMatchObject({ uiChoice: { block_id: 'ui_1', option_id: 'si' } });
  });

  it('quando la conversazione va avanti si spengono, e la scelta resta segnata', () => {
    setup(ANSWERED);
    expect(button()).toHaveProperty('disabled', true);
    expect(button().getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByText('pulsante scelto')).toBeTruthy();
  });

  it('spenti anche se va avanti senza una scelta, a turno in corso e con la coda', () => {
    setup([...ASKED, { id: 'u2', sender: 'user', content: 'aspetta', timestamp: '' }]);
    expect(button()).toHaveProperty('disabled', true);
    cleanup();
    setup(ASKED, { isLoading: true });
    expect(button()).toHaveProperty('disabled', true);
    cleanup();
    setup(ASKED, { queuedMessages: [{ queue_id: 'q1', task: 'poi', created_at: '', images: 0 }] });
    expect(button()).toHaveProperty('disabled', true);
  });

  it('la risposta a un pulsante non si rigenera, e il messaggio del pulsante non si modifica', () => {
    setup(ANSWERED);
    // Restano quelli dello scambio scritto
    expect(screen.getAllByTitle('Rigenera risposta dal prompt precedente')).toHaveLength(1);
    expect(screen.getAllByTitle('Modifica prompt')).toHaveLength(1);
  });
});
