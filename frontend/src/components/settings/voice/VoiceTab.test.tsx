import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { VoiceSettings } from '../../../api/settings';
import type { CallRecordingsSummary } from '../../../api/voice';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { VoiceTab } from './VoiceTab';

const voice: VoiceSettings = {
  listen_engine: { value: 'model', source: 'default' },
  listen_model: { value: 'omni', source: 'env' },
  speech_engine: { value: 'model', source: 'default' },
  speech_model: { value: '', source: 'default' },
  voice_name: { value: '', source: 'default' },
  server_voice: { value: '', source: 'default' },
  language: { value: 'it', source: 'env' },
  call_pause_ms: { value: 600, source: 'default' },
  vocabulary: { value: 'homelab', source: 'ui' },
  check_heard: { value: 'on', source: 'default' },
  keep_call_audio: { value: 'off', source: 'default' },
  status: { provider: 'llamacpp', server_configured: true, server_reachable: true, server_voices: ['paola', 'riccardo'], listen_server_configured: true, listen_server_reachable: true },
};
const models = {
  title: { value: 'piccolo', source: 'env' },
  route: { value: '', source: 'default' },
  status: { provider: 'llamacpp', roles: [{ role: 'title', description: 'Titolo della conversazione' }, { role: 'route', description: 'Router della modalità' }] },
};
const catalog = { providers: [{ name: 'llamacpp', models: [{ id: 'omni' }, { id: 'piccolo' }] }, { name: 'cloud', models: [{ id: 'lontano' }] }], default: null };

const nothingKept: CallRecordingsSummary = { enabled: false, count: 0, seconds: 0, oldest_at: null, next_expiry: null };
const twoKept: CallRecordingsSummary = { enabled: true, count: 2, seconds: 75.4, oldest_at: '2026-12-24T10:00:00+00:00', next_expiry: '2026-12-25T10:00:00+00:00' };
const keeping: VoiceSettings = { ...voice, keep_call_audio: { value: 'on', source: 'ui' } };

async function setup(settings: VoiceSettings = voice, patch?: (r: RecordedRequest) => Response, recordings: () => Response = () => jsonResponse(nothingKept), erase: () => Response = () => jsonResponse({ deleted: 2 })) {
  const backend = mockBackend({
    'GET /v1/voice/recordings': recordings,
    'DELETE /v1/voice/recordings': erase,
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

  it('passa l\'ascolto al server di trascrizione e gli dice le parole dell\'utente', async () => {
    const { requests } = await setup();
    fireEvent.click(card().getByRole('radio', { name: 'Server di trascrizione' }));
    expect(card().queryByLabelText('Modello che ascolta')).toBeNull();
    fireEvent.change(card().getByLabelText('Parole che uso spesso'), { target: { value: 'homelab, Qwen4' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    await waitFor(() => expect(patches(requests)).toEqual([['/v1/settings/voice', { fields: { listen_engine: 'server', vocabulary: 'homelab, Qwen4' } }]]));
  });

  it('il controllo di ciò che ha sentito si spegne, e il vocabolario con lui', async () => {
    const { requests } = await setup();
    fireEvent.click(card().getByRole('checkbox', { name: 'Controlla le parole prima di usarle' }));
    expect(card().queryByLabelText('Parole che uso spesso')).toBeNull();
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    await waitFor(() => expect(patches(requests)).toEqual([['/v1/settings/voice', { fields: { check_heard: 'off' } }]]));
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

  it('l\'audio delle chiamate si conserva solo se lo si chiede', async () => {
    const { requests } = await setup();
    const box = card().getByRole('checkbox', { name: 'Conserva l\'audio delle chiamate per un giorno' }) as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(card().getByText(/Spegnendo l'opzione si cancellano/)).toBeTruthy();
    expect(screen.queryByTestId('call-recordings')).toBeNull(); // nulla di conservato, nulla da cancellare
    fireEvent.click(box);
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    await waitFor(() => expect(patches(requests)).toEqual([['/v1/settings/voice', { fields: { keep_call_audio: 'on' } }]]));
  });

  it('dice quante frasi ci sono e le cancella solo dopo la conferma nell\'app', async () => {
    let deleted = false;
    const { requests } = await setup(keeping, undefined, () => jsonResponse(deleted ? nothingKept : twoKept), () => {
      deleted = true;
      return jsonResponse({ deleted: 2 });
    });
    const kept = await screen.findByTestId('call-recordings');
    expect(kept.textContent).toContain('2 frasi conservate, 1:15 di audio in tutto.');
    expect(kept.textContent).toMatch(/La prima scade il 25\/12, \d\d:00\./);

    const deletes = () => requests.filter((r) => r.method === 'DELETE');
    fireEvent.click(within(kept).getByRole('button', { name: 'Cancella ora' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(deletes()).toEqual([]);

    fireEvent.click(within(kept).getByRole('button', { name: 'Cancella ora' }));
    expect(deletes()).toEqual([]);
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancella' }));
    await waitFor(() => expect(screen.queryByTestId('call-recordings')).toBeNull());
    expect(deletes().map((r) => r.path)).toEqual(['/v1/voice/recordings']);
    expect(screen.getByRole('status').textContent).toContain('Audio delle chiamate cancellato.');
  });

  it('spegnendo l\'opzione il conto delle frasi si rilegge', async () => {
    let off = false;
    await setup(keeping, () => {
      off = true;
      return jsonResponse(voice);
    }, () => jsonResponse(off ? nothingKept : twoKept));
    await screen.findByTestId('call-recordings');
    fireEvent.click(card().getByRole('checkbox', { name: 'Conserva l\'audio delle chiamate per un giorno' }));
    fireEvent.click(card().getByRole('button', { name: 'Salva la voce' }));
    await waitFor(() => expect(screen.queryByTestId('call-recordings')).toBeNull());
  });

  it('una cancellazione non riuscita si dice e le frasi restano', async () => {
    await setup(keeping, undefined, () => jsonResponse(twoKept), () => jsonResponse({ detail: 'disco' }, 500));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancella ora' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancella' }));
    expect((await screen.findByRole('alert')).textContent).toContain('Audio non cancellato');
    expect(screen.getByTestId('call-recordings')).toBeTruthy();
  });
});
