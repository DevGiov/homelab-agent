import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AgentSettings, SystemSettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { AgentTab } from './AgentTab';

const agent: AgentSettings = {
  observation_limit: { value: 4000, source: 'default' },
  truncation_limit: { value: 40000, source: 'env' },
  interleaved_thinking: { value: 'auto', source: 'default' },
  watchdog_url: { value: '', source: 'default' },
  status: { watchdog_reachable: null },
};

const system: SystemSettings = {
  metrics_sample_interval_s: { value: 60, source: 'default' },
  metrics_retention_days: { value: 30, source: 'default' },
  automation_scheduler: { value: true, source: 'default' },
  status: { sampler_running: true, scheduler_running: true },
};

interface Options {
  agent?: AgentSettings;
  system?: SystemSettings;
  patchAgent?: (r: RecordedRequest) => Response;
  patchSystem?: (r: RecordedRequest) => Response;
}

function setup(opts: Options = {}) {
  const backend = mockBackend({
    'GET /v1/settings/agent': () => jsonResponse(opts.agent ?? agent),
    'PATCH /v1/settings/agent': opts.patchAgent ?? (() => jsonResponse(opts.agent ?? agent)),
    'POST /v1/settings/agent/reset': () => jsonResponse(agent),
    'GET /v1/settings/system': () => jsonResponse(opts.system ?? system),
    'PATCH /v1/settings/system': opts.patchSystem ?? (() => jsonResponse(opts.system ?? system)),
    'POST /v1/settings/system/reset': () => jsonResponse(system),
  });
  render(<AgentTab />);
  return backend;
}

const limits = () => within(screen.getByTestId('agent-limits'));
const services = () => within(screen.getByTestId('agent-system'));
const ready = async () => {
  await screen.findByLabelText('Indirizzo del watchdog');
  await screen.findByLabelText('Conservazione delle metriche (giorni)');
};
const input = (label: string) => screen.getByLabelText(label) as HTMLInputElement;
const type = (label: string, value: string) => fireEvent.change(input(label), { target: { value } });
const bodies = (requests: RecordedRequest[], section: string) => requests.filter((r) => r.method === 'PATCH' && r.path === `/v1/settings/${section}`).map((r) => r.body);
const disabled = (el: HTMLElement) => el.hasAttribute('disabled');
const saveLimits = () => limits().getByRole('button', { name: 'Salva «Limiti e modelli»' });
const saveSystem = () => services().getByRole('button', { name: 'Salva «Metriche e automazioni»' });
const refusal = (message: string) => jsonResponse({ detail: { code: 'confirm_required', message } }, 409);

afterEach(cleanup);

describe('scheda Agente', () => {
  it('mostra i valori e la loro origine', async () => {
    setup();
    await ready();
    expect(input('Caratteri riletti di ogni risultato').value).toBe('4000');
    expect(input('Caratteri di tutti i risultati per la risposta').value).toBe('40000');
    expect(limits().getByTestId('origin-truncation_limit').textContent).toBe('(da .env)');
    expect((screen.getByLabelText('Ragionamento tra i passi') as HTMLSelectElement).value).toBe('auto');
    expect(limits().queryByTestId('watchdog-status')).toBeNull();
    expect(input('Controllo dei servizi (secondi)').value).toBe('60');
    expect(input('Automazioni programmate').checked).toBe(true);
    expect(services().queryByText(/non partono|non è in funzione/)).toBeNull();
    expect(disabled(saveLimits())).toBe(true);
    expect(disabled(saveSystem())).toBe(true);
  });

  it('salva i campi cambiati, con i numeri come numeri', async () => {
    const { requests } = setup();
    await ready();
    type('Caratteri riletti di ogni risultato', '6000');
    fireEvent.change(screen.getByLabelText('Ragionamento tra i passi'), { target: { value: 'off' } });
    type('Indirizzo del watchdog', ' http://watchdog.example.test ');
    fireEvent.click(saveLimits());
    await waitFor(() => expect(bodies(requests, 'agent')).toHaveLength(1));
    expect(bodies(requests, 'agent')[0]).toEqual({ fields: { observation_limit: 6000, interleaved_thinking: 'off', watchdog_url: 'http://watchdog.example.test' } });
  });

  it.each([
    ['Caratteri riletti di ogni risultato', '499', 'da 500 a 50000'],
    ['Caratteri riletti di ogni risultato', '', 'da 500 a 50000'],
    ['Caratteri riletti di ogni risultato', '50000', 'Non può stare sotto'],
    ['Caratteri di tutti i risultati per la risposta', '400001', 'da 5000 a 400000'],
    ['Indirizzo del watchdog', 'watchdog:8080', 'http://'],
    ['Controllo dei servizi (secondi)', '9', '0 (spento) o un numero intero da 10 a 3600'],
    ['Controllo dei servizi (secondi)', '', '0 (spento)'],
    ['Conservazione delle metriche (giorni)', '366', 'da 1 a 365'],
  ])('«%s» = «%s» non si salva', async (label, value, message) => {
    const { requests } = setup();
    await ready();
    type(label, value);
    expect(screen.getByRole('alert').textContent).toContain(message);
    expect(disabled(saveLimits())).toBe(true);
    expect(disabled(saveSystem())).toBe(true);
    expect(requests.filter((r) => r.method === 'PATCH')).toHaveLength(0);
  });

  it('0 spegne il controllo dei servizi', async () => {
    const { requests } = setup();
    await ready();
    type('Controllo dei servizi (secondi)', '0');
    fireEvent.click(saveSystem());
    await waitFor(() => expect(bodies(requests, 'system')).toEqual([{ fields: { metrics_sample_interval_s: 0 } }]));
  });

  it("l'interruttore delle automazioni salva subito, e da spento la scheda dice che non partono", async () => {
    const off: SystemSettings = { ...system, automation_scheduler: { value: false, source: 'ui' }, status: { sampler_running: true, scheduler_running: false } };
    const { requests } = setup({ patchSystem: () => jsonResponse(off) });
    await ready();
    fireEvent.click(input('Automazioni programmate'));
    await waitFor(() => expect(bodies(requests, 'system')).toEqual([{ fields: { automation_scheduler: false } }]));
    expect(await services().findByText(/Le automazioni programmate non partono/)).toBeTruthy();
    expect(services().queryByText(/non è in funzione/)).toBeNull();
  });

  it('dice quando ciò che è acceso non gira, e se il watchdog risponde', async () => {
    setup({
      agent: { ...agent, watchdog_url: { value: 'http://watchdog.example.test', source: 'ui' }, status: { watchdog_reachable: false } },
      system: { ...system, status: { sampler_running: false, scheduler_running: false } },
    });
    await ready();
    expect(limits().getByTestId('watchdog-status').textContent).toContain('non risponde');
    expect(services().getByText('Il controllo dei servizi non è in funzione.')).toBeTruthy();
    expect(services().getByText('Accese, ma lo scheduler non è in funzione.')).toBeTruthy();
  });

  it('abbassare la conservazione chiede conferma e la ripete con confirm true', async () => {
    const { requests } = setup({ patchSystem: (r) => (r.body?.confirm ? jsonResponse(system) : refusal('Quelle più vecchie saranno cancellate.')) });
    await ready();
    type('Conservazione delle metriche (giorni)', '7');
    fireEvent.click(saveSystem());
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('saranno cancellate. Confermi?');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Conferma' }));
    await waitFor(() => expect(bodies(requests, 'system')).toEqual([{ fields: { metrics_retention_days: 7 } }, { fields: { metrics_retention_days: 7 }, confirm: true }]));
  });

  it('anche "torna al .env" può chiedere conferma; annullando non succede nulla', async () => {
    const withUi: SystemSettings = { ...system, metrics_retention_days: { value: 90, source: 'ui' } };
    const { requests } = setup({ system: withUi, patchSystem: () => refusal('Si conserveranno meno giorni.') });
    await ready();
    fireEvent.click(services().getByRole('button', { name: 'Riporta «Conservazione delle metriche (giorni)» al .env' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(disabled(input('Conservazione delle metriche (giorni)'))).toBe(false));
    expect(bodies(requests, 'system')).toEqual([{ fields: { metrics_retention_days: null } }]);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('il ripristino di un riquadro chiede conferma', async () => {
    const { requests } = setup();
    await ready();
    const reset = () => requests.filter((r) => r.method === 'POST' && r.path === '/v1/settings/system/reset');
    fireEvent.click(services().getByRole('button', { name: 'Ripristina il .env di «Metriche e automazioni»' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(reset()).toHaveLength(0);
    fireEvent.click(services().getByRole('button', { name: 'Ripristina il .env di «Metriche e automazioni»' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(reset()).toHaveLength(1));
  });
});
