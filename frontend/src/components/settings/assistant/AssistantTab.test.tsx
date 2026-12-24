import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AssistantSettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { AssistantTab } from './AssistantTab';

const settings: AssistantSettings = { name: { value: 'Ada', source: 'ui' }, persona: { value: 'Breve.', source: 'env' } };

async function setup(patch?: (r: RecordedRequest) => Response) {
  const backend = mockBackend({
    'GET /v1/settings/assistant': () => jsonResponse(settings),
    'PATCH /v1/settings/assistant': patch ?? (() => jsonResponse(settings)),
    'POST /v1/settings/assistant/reset': () => jsonResponse(settings),
  });
  const onClose = vi.fn();
  render(<AssistantTab onClose={onClose} />);
  await screen.findByLabelText('Nome');
  return { ...backend, onClose };
}

const name = () => screen.getByLabelText('Nome') as HTMLInputElement;
const persona = () => screen.getByLabelText('Carattere') as HTMLTextAreaElement;
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Salva «Nome e carattere»' }));
const sent = (requests: RecordedRequest[], method: string) => requests.filter((r) => r.method === method).map((r) => r.body);

afterEach(cleanup);

describe('scheda Assistente', () => {
  it('mostra i due campi con limiti, spiegazioni, contatore e origine', async () => {
    await setup();
    expect([name().value, name().maxLength, name().type]).toEqual(['Ada', 40, 'text']);
    expect([persona().value, persona().maxLength, persona().tagName]).toEqual(['Breve.', 600, 'TEXTAREA']);
    const card = screen.getByTestId('assistant-card');
    expect(card.textContent).toContain('Come si chiama. Vuoto: nessun nome.');
    expect(card.textContent).toContain(
      'Come vuoi che sia e che ti risponda: tono, lunghezza, cosa evitare. Arriva a ogni modello, anche a quelli cloud: non scrivere dati su di te, il controllo riconosce solo i più comuni (email, telefoni, password). Per quelli c\'è il Profilo.',
    );
    expect(card.textContent).toContain('6 / 600');
    expect(screen.getByTestId('origin-name').textContent).not.toBe(screen.getByTestId('origin-persona').textContent);
    fireEvent.change(persona(), { target: { value: 'Breve e diretto.' } });
    expect(card.textContent).toContain('16 / 600');
  });

  it('salva i campi cambiati', async () => {
    const { requests } = await setup();
    fireEvent.change(name(), { target: { value: 'Bea' } });
    fireEvent.change(persona(), { target: { value: 'Ironica.' } });
    save();
    await waitFor(() => expect(sent(requests, 'PATCH')).toEqual([{ fields: { name: 'Bea', persona: 'Ironica.' } }]));
    await screen.findByText('Impostazioni salvate.');
  });

  it('un campo della UI torna al .env, e la sezione si ripristina dopo una conferma', async () => {
    const { requests } = await setup();
    expect(screen.queryByRole('button', { name: 'Riporta «Carattere» al .env' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Riporta «Nome» al .env' }));
    await waitFor(() => expect(sent(requests, 'PATCH')).toEqual([{ fields: { name: null } }]));
    await waitFor(() => expect((screen.getByRole('button', { name: /Ripristina il .env/ }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: /Ripristina il .env/ }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(requests.some((r) => r.path.endsWith('/reset'))).toBe(true));
  });

  it('un 422 mostra il messaggio del backend e la bozza resta', async () => {
    const message = 'Il carattere contiene una password: toglila, arriva anche ai modelli cloud.';
    await setup(() => jsonResponse({ detail: message }, 422));
    fireEvent.change(persona(), { target: { value: 'la password è segreta' } });
    save();
    expect((await screen.findByRole('alert')).textContent).toContain(message);
    expect(persona().value).toBe('la password è segreta');
  });

  it('il link «Profilo» chiude le impostazioni e porta alla memoria', async () => {
    window.history.replaceState(null, '', '/');
    const { onClose } = await setup();
    const link = screen.getByRole('link', { name: 'Profilo' });
    expect(link.getAttribute('href')).toBe('/memoria');
    fireEvent.click(link);
    expect(onClose).toHaveBeenCalled();
    expect(window.location.pathname).toBe('/memoria');
  });
});
