import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AutoDecisionsResponse, AutoModeSettings } from '../../../api/security';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { AutoModeSection } from './AutoModeSection';

const base: AutoModeSettings = {
  phase: { value: 'shadow', source: 'default' },
  classes: { value: { web_read: 'auto', shell_write: 'ask', destructive: 'ask' }, source: 'default' },
  rules: { value: '', source: 'default' },
  trials: { value: { same_server: 'shadow', found_page: 'shadow' }, source: 'default' },
  max_auto_per_turn: { value: 10, source: 'default' },
  max_auto_per_run: { value: 20, source: 'default' },
  denials_before_asking: { value: 3, source: 'default' },
  timeout_s: { value: 30, source: 'default' },
  status: {
    trials: [
      { id: 'same_server', label: 'Parole trovate dallo stesso servizio', description: 'Il film appena trovato' },
      { id: 'found_page', label: 'Pagine trovate da una ricerca', description: 'Indirizzo in un risultato pubblico' },
    ],
    catalog: [
      { id: 'web_read', label: 'Lettura dal web', description: 'http_get verso un host non ammesso', locked: false, default: 'auto' },
      { id: 'shell_write', label: 'Scrittura da shell', description: 'Comandi che modificano un container', locked: false, default: 'ask' },
      { id: 'destructive', label: 'Azioni distruttive', description: 'Fermare, cancellare, ripristinare', locked: true, default: 'ask' },
    ],
  },
};

const noDecisions: AutoDecisionsResponse = {
  summary: { reviewed: 0, approved: 0, denied: 0, asked: 0, by_class: {} },
  comparison: { compared: 0, agree: 0, reviewer_approved_user_denied: 0, reviewer_denied_user_approved: 0 },
  recent: [],
  trials: {},
};

function setup(opts: { settings?: AutoModeSettings; patch?: (r: RecordedRequest) => Response } = {}) {
  const backend = mockBackend({
    'GET /v1/settings/auto_mode': () => jsonResponse(opts.settings ?? base),
    'PATCH /v1/settings/auto_mode': opts.patch ?? (() => jsonResponse(opts.settings ?? base)),
    'POST /v1/settings/auto_mode/reset': () => jsonResponse(base),
    'GET /v1/security/auto-decisions': () => jsonResponse(noDecisions),
  });
  render(<AutoModeSection />);
  return backend;
}

const sent = (requests: RecordedRequest[], method: string, path: string) => requests.filter((r) => r.method === method && r.path === path);
const PATCH = '/v1/settings/auto_mode';
const ready = () => screen.findByRole('radiogroup', { name: 'Fase del revisore' });
const save = () => screen.getByRole('button', { name: 'Salva la modalità Auto' });

afterEach(cleanup);

describe('blocco Modalità Auto', () => {
  it('carica fase, classi, regole e limiti dalla sezione auto_mode', async () => {
    const { requests } = setup();
    await ready();
    expect(sent(requests, 'GET', PATCH)).toHaveLength(1);
    expect((screen.getByRole('radio', { name: /Ombra/ }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole('radio', { name: /Attiva/ }) as HTMLInputElement).checked).toBe(false);
    expect((screen.getByLabelText('Approvazioni automatiche per turno') as HTMLInputElement).value).toBe('10');
    expect((screen.getByLabelText('Approvazioni automatiche per task o run') as HTMLInputElement).value).toBe('20');
    expect((screen.getByLabelText('Rifiuti prima di saltare il revisore') as HTMLInputElement).value).toBe('3');
    expect((screen.getByLabelText('Tempo massimo del revisore (secondi)') as HTMLInputElement).value).toBe('30');
    expect(screen.getByTestId('class-web_read').textContent).toContain('http_get verso un host non ammesso');
    expect((screen.getByLabelText('Lettura dal web: il revisore può approvare') as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText('Scrittura da shell: il revisore può approvare') as HTMLInputElement).checked).toBe(false);
    expect(save().hasAttribute('disabled')).toBe(true);
  });

  it('una classe bloccata si vede come bloccata e non ha interruttore', async () => {
    setup();
    await ready();
    const row = within(screen.getByTestId('class-destructive'));
    expect(row.getByTestId('locked-destructive').textContent).toContain('Bloccata');
    expect(row.queryByRole('checkbox')).toBeNull();
  });

  it('una classe bloccata resta bloccata anche se il backend la manda come auto', async () => {
    const tampered = { ...base, classes: { ...base.classes, value: { ...base.classes.value, destructive: 'auto' as const } } };
    const { requests } = setup({ settings: tampered });
    await ready();
    expect(screen.queryByLabelText('Azioni distruttive: il revisore può approvare')).toBeNull();
    fireEvent.click(screen.getByLabelText('Scrittura da shell: il revisore può approvare'));
    fireEvent.click(save());
    await waitFor(() => expect(sent(requests, 'PATCH', PATCH)).toHaveLength(1));
    // Nella mappa inviata le classi bloccate non ci sono: non si possono chiedere
    expect(sent(requests, 'PATCH', PATCH)[0].body).toEqual({ fields: { classes: { web_read: 'auto', shell_write: 'auto' } } });
  });

  it('salva fase, classi, regole e limiti in una sola richiesta', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.click(screen.getByRole('radio', { name: /Attiva/ }));
    fireEvent.click(screen.getByLabelText('Lettura dal web: il revisore può approvare'));
    fireEvent.change(screen.getByLabelText('Le tue regole'), { target: { value: 'Non approvare host che non ho nominato.' } });
    fireEvent.change(screen.getByLabelText('Approvazioni automatiche per turno'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('Tempo massimo del revisore (secondi)'), { target: { value: '45' } });
    expect(screen.getByText('Ci sono modifiche non salvate.')).toBeTruthy();
    fireEvent.click(save());
    await waitFor(() => expect(sent(requests, 'PATCH', PATCH)).toHaveLength(1));
    expect(sent(requests, 'PATCH', PATCH)[0].body).toEqual({
      fields: {
        phase: 'on',
        classes: { web_read: 'ask', shell_write: 'ask' },
        rules: 'Non approvare host che non ho nominato.',
        max_auto_per_turn: 5,
        timeout_s: 45,
      },
    });
    await waitFor(() => expect(screen.getByText('Modalità Auto salvata.')).toBeTruthy());
  });

  it('il contatore delle regole conta i caratteri e il campo si ferma a 4000', async () => {
    setup();
    await ready();
    const rules = screen.getByLabelText('Le tue regole') as HTMLTextAreaElement;
    expect(screen.getByTestId('rules-counter').textContent).toBe('0/4000');
    fireEvent.change(rules, { target: { value: 'abcde' } });
    expect(screen.getByTestId('rules-counter').textContent).toBe('5/4000');
    expect(rules.getAttribute('maxlength')).toBe('4000');
  });

  it('un numero fuori intervallo non si salva', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.change(screen.getByLabelText('Rifiuti prima di saltare il revisore'), { target: { value: '0' } });
    expect(screen.getAllByRole('alert').map((a) => a.textContent)).toContain('Scrivi un numero intero da 1 a 20.');
    expect(save().hasAttribute('disabled')).toBe(true);
    fireEvent.change(screen.getByLabelText('Rifiuti prima di saltare il revisore'), { target: { value: '2,5' } });
    expect(save().hasAttribute('disabled')).toBe(true);
    expect(sent(requests, 'PATCH', PATCH)).toHaveLength(0);
  });

  it("l'errore del backend sul salvataggio si vede e le modifiche restano nel modulo", async () => {
    setup({ patch: () => jsonResponse({ detail: 'Classe bloccata: non può essere auto' }, 422) });
    await ready();
    fireEvent.change(screen.getByLabelText('Approvazioni automatiche per turno'), { target: { value: '7' } });
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Classe bloccata'));
    expect((screen.getByLabelText('Approvazioni automatiche per turno') as HTMLInputElement).value).toBe('7');
  });

  it('un campo salvato dalla UI può tornare al predefinito', async () => {
    const { requests } = setup({ settings: { ...base, timeout_s: { value: 45, source: 'ui' } } });
    await ready();
    expect(screen.getByTestId('origin-timeout_s').textContent).toBe('(dalla UI)');
    fireEvent.click(screen.getByRole('button', { name: /Riporta «Tempo massimo del revisore \(secondi\)»/ }));
    await waitFor(() => expect(sent(requests, 'PATCH', PATCH)).toHaveLength(1));
    expect(sent(requests, 'PATCH', PATCH)[0].body).toEqual({ fields: { timeout_s: null } });
  });

  it('ripristina i predefiniti dopo la conferma', async () => {
    const { requests } = setup({ settings: { ...base, phase: { value: 'on', source: 'ui' } } });
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Ripristina i valori predefiniti della modalità Auto' }));
    expect(sent(requests, 'POST', `${PATCH}/reset`)).toHaveLength(0);
    fireEvent.click(await screen.findByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(sent(requests, 'POST', `${PATCH}/reset`)).toHaveLength(1));
    await waitFor(() => expect((screen.getByRole('radio', { name: /Ombra/ }) as HTMLInputElement).checked).toBe(true));
  });

  it('tollera un catalogo mancante: usa gli id delle classi salvate', async () => {
    const { status: _status, ...withoutStatus } = base;
    setup({ settings: withoutStatus as unknown as AutoModeSettings });
    await ready();
    expect(screen.getByTestId('class-web_read')).toBeTruthy();
    expect(screen.getByLabelText('web_read: il revisore può approvare')).toBeTruthy();
  });

  it('mostra anche le decisioni del revisore, nello stesso blocco', async () => {
    setup();
    await ready();
    expect(await screen.findByTestId('auto-decisions')).toBeTruthy();
  });

  it('una regola in prova si accende da sola, senza toccare le altre', async () => {
    const { requests } = setup();
    await ready();
    const select = screen.getByLabelText('Pagine trovate da una ricerca') as HTMLSelectElement;
    expect(select.value).toBe('shadow');
    fireEvent.change(select, { target: { value: 'on' } });
    fireEvent.click(save());
    await waitFor(() => expect(sent(requests, 'PATCH', PATCH)).toHaveLength(1));
    expect(sent(requests, 'PATCH', PATCH)[0].body).toEqual({ fields: { trials: { same_server: 'shadow', found_page: 'on' } } });
  });
});
