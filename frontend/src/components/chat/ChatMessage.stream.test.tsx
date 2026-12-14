import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import { ChatMessage } from './ChatMessage';

afterEach(cleanup);

const models = { defaultModel: null } as never;
const base: FormattedMessage = { id: 'a1', sender: 'assistant', content: '', timestamp: '10:00' };

const renderMessage = (msg: FormattedMessage, isLoading = true) =>
  render(
    <ChatMessage
      message={msg}
      threadId="t1"
      isLast
      isLoading={isLoading}
      isPaused={false}
      actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
      models={models}
      editDefaults={{ mode: 'auto', model: null }}
    />,
  );

describe('ChatMessage in corso: indicatore di attesa', () => {
  it('un ragionamento di soli spazi non lascia la bolla vuota: resta l\'indicatore', () => {
    renderMessage({ ...base, reasoning_content: '  \n  ' });
    expect(screen.getByText('Ragionamento ed esecuzione...')).toBeTruthy();
  });

  it('con un ragionamento vero non c\'è l\'indicatore di attesa', () => {
    renderMessage({ ...base, reasoning_content: 'Penso al problema' });
    expect(screen.queryByText('Ragionamento ed esecuzione...')).toBeNull();
  });

  it('in attesa, lo `step` in corso dice quale tool gira', () => {
    renderMessage({ ...base, liveStep: { tool: 'web_search' } });
    expect(screen.getByRole('status').textContent).toBe('In esecuzione: web_search…');
  });

  it('la nota di avanzamento prende il posto del testo generico e del tool in corso', () => {
    renderMessage({ ...base, liveNote: 'Controllo il calendario di domani.', liveStep: { tool: 'list_events' } });
    expect(screen.getByRole('status').textContent).toBe('Controllo il calendario di domani.');
    expect(screen.queryByText('Ragionamento ed esecuzione...')).toBeNull();
  });

  it('con un ragionamento già arrivato la nota sta sotto, in una riga', () => {
    renderMessage({ ...base, reasoning_content: 'Penso', liveNote: 'Cerco nel calendario.' });
    expect(screen.getByRole('status').textContent).toBe('Cerco nel calendario.');
  });

  it('la riconnessione ha la precedenza sulla nota', () => {
    renderMessage({ ...base, liveNote: 'Cerco nel calendario.', reconnecting: true });
    expect(screen.getByRole('status').textContent).toBe('Riconnessione…');
  });

  it('dopo una caduta dello stream il messaggio resta e dice "Riconnessione…", anche col testo già arrivato', () => {
    renderMessage({ ...base, content: 'Risposta parziale', reconnecting: true });
    expect(screen.getByText('Risposta parziale')).toBeTruthy();
    expect(screen.getByRole('status').textContent).toBe('Riconnessione…');
  });

  it('a turno finito l\'avviso non c\'è, anche se il messaggio lo portava', () => {
    renderMessage({ ...base, content: 'Fatto', reconnecting: true }, false);
    expect(screen.queryByText('Riconnessione…')).toBeNull();
  });
});
