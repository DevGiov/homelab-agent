import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CatalogProvider } from '../../api/providers';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

// La conversazione ha il suo modello: il test guarda se l'invio chiede conferma prima di scambiarlo sulla GPU
vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const llama = (loaded: string): CatalogProvider => ({
  name: 'llamacpp',
  display_name: 'llama-swap',
  kind: 'openai_compat',
  cloud: false,
  clearance: 'private',
  healthy: true,
  models: ['Strata-35B', 'PXQN-27B'].map((id) => ({ id, is_vision: false, input_modalities: ['text'], is_loaded: id === loaded })),
});

const bedrock: CatalogProvider = {
  name: 'bedrock',
  display_name: 'AWS Bedrock',
  kind: 'bedrock',
  cloud: true,
  clearance: 'internal',
  healthy: true,
  models: [{ id: 'claude-sonnet', is_vision: true, input_modalities: ['text'] }],
};

function setup(threadModel: { provider: string; model: string } | null, loaded = 'Strata-35B') {
  mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [llama(loaded), bedrock], default: { provider: 'llamacpp', model: 'PXQN-27B' } }) });
  const onSendMessage = vi.fn().mockResolvedValue(undefined);
  render(
    <ThemeProvider>
    <Chat
      currentThreadId="t1"
      threadModel={threadModel}
      messages={[]}
      onSendMessage={onSendMessage}
      isLoading={false}
      error={null}
      onClearError={() => {}}
    />
    </ThemeProvider>,
  );
  return { onSendMessage };
}

const write = (text: string) => {
  fireEvent.change(screen.getByRole('textbox'), { target: { value: text } });
  fireEvent.submit(screen.getByRole('textbox').closest('form')!);
};

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

describe('Chat: modello di partenza e conferma all\'invio', () => {
  it('una conversazione nuova parte dal modello caricato, non dal predefinito del backend', async () => {
    const { onSendMessage } = setup(null);
    await waitFor(() => expect(screen.getByRole('button', { name: /Strata-35B/ })).toBeTruthy());
    write('ciao');
    // Il modello in memoria è quello scelto: nessuna conferma, l'invio parte
    await waitFor(() => expect(onSendMessage).toHaveBeenCalled());
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onSendMessage.mock.calls[0][1]).toMatchObject({ provider: 'llamacpp', model: 'Strata-35B' });
  });

  it('se il modello della conversazione non è quello in memoria, l\'invio chiede conferma prima', async () => {
    const { onSendMessage } = setup({ provider: 'llamacpp', model: 'PXQN-27B' });
    await waitFor(() => expect(screen.getByRole('button', { name: /PXQN-27B/ })).toBeTruthy());
    write('ciao');
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('«Strata-35B» è ora in memoria sulla GPU. Caricare «PXQN-27B» lo scarica');
    expect(onSendMessage).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Carica «PXQN-27B»' }));
    await waitFor(() => expect(onSendMessage).toHaveBeenCalledTimes(1));
    expect(onSendMessage.mock.calls[0][1]).toMatchObject({ provider: 'llamacpp', model: 'PXQN-27B' });
  });

  it('«Annulla» non manda il messaggio', async () => {
    const { onSendMessage } = setup({ provider: 'llamacpp', model: 'PXQN-27B' });
    await waitFor(() => expect(screen.getByRole('button', { name: /PXQN-27B/ })).toBeTruthy());
    write('ciao');
    await screen.findByRole('alertdialog');
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(onSendMessage).not.toHaveBeenCalled();
  });

  it('«Annulla» lascia il testo scritto nel campo; confermando poi, il messaggio parte e il campo si svuota', async () => {
    const { onSendMessage } = setup({ provider: 'llamacpp', model: 'PXQN-27B' });
    await waitFor(() => expect(screen.getByRole('button', { name: /PXQN-27B/ })).toBeTruthy());
    write('ciao');
    await screen.findByRole('alertdialog');
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('ciao');

    fireEvent.submit(screen.getByRole('textbox').closest('form')!);
    await screen.findByRole('alertdialog');
    fireEvent.click(screen.getByRole('button', { name: 'Carica «PXQN-27B»' }));
    await waitFor(() => expect(onSendMessage).toHaveBeenCalledTimes(1));
    await waitFor(() => expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe(''));
  });

  it('un modello cloud non chiede nulla', async () => {
    const { onSendMessage } = setup({ provider: 'bedrock', model: 'claude-sonnet' });
    await waitFor(() => expect(screen.getByRole('button', { name: /claude-sonnet/ })).toBeTruthy());
    write('ciao');
    await waitFor(() => expect(onSendMessage).toHaveBeenCalled());
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });
});
