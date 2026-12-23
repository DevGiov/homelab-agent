import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { VoiceSettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { VoiceTab } from './VoiceTab';

const voice: VoiceSettings = {
  listen_model: { value: 'omni', source: 'env' },
  speech_engine: { value: 'model', source: 'default' },
  speech_model: { value: '', source: 'default' },
  voice_name: { value: '', source: 'default' },
  server_voice: { value: '', source: 'default' },
  language: { value: 'it', source: 'env' },
  call_pause_ms: { value: 600, source: 'default' },
  status: { provider: 'llamacpp', server_configured: true, server_reachable: true, server_voices: ['paola', 'riccardo'] },
};
const models = {
  title: { value: 'piccolo', source: 'env' },
  route: { value: '', source: 'default' },
  status: { provider: 'llamacpp', roles: [{ role: 'title', description: 'Titolo della conversazione' }, { role: 'route', description: 'Router della modalità' }] },
};
const catalog = { providers: [{ name: 'llamacpp', models: [{ id: 'omni' }, { id: 'piccolo' }] }, { name: 'cloud', models: [{ id: 'lontano' }] }], default: null };

async function setup(settings: VoiceSettings = voice, patch?: (r: RecordedRequest) => Response) {
  const backend = mockBackend({
    'GET /v1/settings/voice': () => jsonResponse(settings),
    'PATCH /v1/settings/voice': patch ?? (() => jsonResponse(settings)),
    'GET /v1/settings/models': () => jsonResponse(models),
    'PATCH /v1/settings/models': () => jsonResponse(models),
    'GET /v1/models': () => jsonResponse(catalog),
  });
  render(<VoiceTab />);
  await screen.findByTestId('voice-card');
  await screen.findByTestId('roles-card');
  return backend;
}

const card = () => within(screen.getByTestId('voice-card'));
const roles = () => within(screen.getByTestId('roles-card'));
const patches = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'PATCH').map((r) => [r.path, r.body]);

afterEach(cleanup);

describe('scheda Voce e modelli', () => {
  it('la pausa di fine frase si salva come numero', async () => {
    const { requests } = await setup();
    fireEvent.change(card().getByLabelText('Pausa di fine frase nella chiamata'), { target: { value: '1000' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    await waitFor(() => expect(patches(requests)).toEqual([['/v1/settings/voice', { fields: { call_pause_ms: 1000 } }]]));
  });

  it('passa la lettura al server di sintesi con la voce scelta, in una sola modifica', async () => {
    const { requests } = await setup();
    expect(card().queryByLabelText('Voce del server')).toBeNull();
    fireEvent.click(card().getByRole('radio', { name: 'Server di sintesi' }));
    fireEvent.change(card().getByLabelText('Voce del server'), { target: { value: 'riccardo' } });
    // La prova usa ciò che è salvato
    expect((card().getByRole('button', { name: 'Ascolta una prova' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    await waitFor(() => expect(patches(requests)).toEqual([['/v1/settings/voice', { fields: { speech_engine: 'server', server_voice: 'riccardo' } }]]));
    await waitFor(() => expect((card().getByRole('button', { name: 'Ascolta una prova' }) as HTMLButtonElement).disabled).toBe(false));
  });

  it('senza server di sintesi la scelta è spenta e dice cosa manca', async () => {
    await setup({ ...voice, status: { ...voice.status, server_configured: false, server_reachable: false, server_voices: [] } });
    expect((card().getByRole('radio', { name: 'Server di sintesi' }) as HTMLInputElement).disabled).toBe(true);
    expect(card().getByText(/imposta SPEECH_URL/)).toBeTruthy();
  });

  it('senza un modello che ascolta né uno che legge la prova è spenta', async () => {
    await setup({ ...voice, listen_model: { value: '', source: 'default' } });
    expect((card().getByRole('button', { name: 'Ascolta una prova' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('un errore del salvataggio si vede e la bozza resta', async () => {
    await setup(voice, () => jsonResponse({ detail: { code: 'invalid', message: 'La lingua vuole un codice.' } }, 422));
    fireEvent.change(card().getByLabelText('Lingua'), { target: { value: 'en' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    expect((await screen.findByRole('alert')).textContent).toContain('La lingua vuole un codice.');
    expect((card().getByLabelText('Lingua') as HTMLSelectElement).value).toBe('en');
  });

  it('il titolo torna al modello della conversazione; si offrono solo i modelli del provider locale', async () => {
    const { requests } = await setup();
    const title = roles().getByRole('combobox', { name: 'Titolo della conversazione' }) as HTMLInputElement;
    expect(title.value).toBe('piccolo');
    fireEvent.focus(title);
    await waitFor(() => expect(roles().getAllByRole('option').map((o) => o.textContent)).toEqual(['Quello della conversazione', 'omni', 'piccolo']));
    fireEvent.click(roles().getByRole('option', { name: 'Quello della conversazione' }));
    fireEvent.click(roles().getByRole('button', { name: 'Salva i modelli' }));
    await waitFor(() => expect(patches(requests)).toEqual([['/v1/settings/models', { fields: { title: '' } }]]));
  });
});
