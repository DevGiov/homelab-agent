import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { ExecutorCliInfo } from '../../../api/executors';
import type { ExecutorSettings, TaskSettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { TaskTab } from './TaskTab';

const tasksBase: TaskSettings = {
  delegation_web: { value: 'auto', source: 'default' },
  delegation_telegram: { value: 'auto', source: 'env' },
  delegation_other: { value: 'always', source: 'ui' },
  cloud_parallel: { value: 2, source: 'default' },
  can_store_secrets: true,
};

const execBase: ExecutorSettings = {
  enabled: { value: false, source: 'default' },
  runner_url: { value: 'http://runner:8765', source: 'env' },
  disabled_clis: { value: ['gamma'], source: 'ui' },
  approved_repos: { value: ['progetti/sito'], source: 'ui' },
  max_parallel_total: { value: 2, source: 'default' },
  max_parallel_per_cli: { value: 1, source: 'default' },
  max_jobs_per_day_per_cli: { value: 10, source: 'default' },
  max_minutes_per_job: { value: 45, source: 'default' },
  secrets: { runner_token: { set: true, source: 'env' } },
  status: {
    runner: {
      reachable: true,
      error: null,
      limits: { max_parallel_total: 4, max_parallel_per_cli: 2, max_jobs_per_day_per_cli: 50, max_minutes_per_job: 120 },
    },
  },
  can_store_secrets: true,
};

const cli = (id: string, name: string, extra: Partial<ExecutorCliInfo> = {}): ExecutorCliInfo => ({
  id,
  name,
  enabled: true,
  available: true,
  running: 0,
  today: 0,
  commands: false,
  local: false,
  resume: false,
  ...extra,
});

/** Nomi inventati: l'interfaccia non ne conosce nessuno. */
const CLIS = [cli('alfa', 'Alfa Code', { today: 3 }), cli('beta', 'Beta Locale', { commands: true, local: true }), cli('gamma', 'Gamma', { available: false, enabled: false })];
const REPOS = { repos: [{ path: 'hackathon/demo', branch: 'main', kind: 'own' }, { path: 'progetti/sito', branch: 'dev', kind: 'own' }] };

function setup(opts: { tasks?: TaskSettings; exec?: ExecutorSettings; patchExec?: (r: RecordedRequest) => Response; patchTasks?: (r: RecordedRequest) => Response; repos?: () => Response } = {}) {
  const backend = mockBackend({
    'GET /v1/executors': () => jsonResponse({ ready: true, clis: CLIS, limits: {}, runner: { reachable: true, error: null } }),
    'GET /v1/executors/repos': opts.repos ?? (() => jsonResponse(REPOS)),
    'GET /v1/settings/tasks': () => jsonResponse(opts.tasks ?? tasksBase),
    'GET /v1/settings/executors': () => jsonResponse(opts.exec ?? execBase),
    'PATCH /v1/settings/tasks': opts.patchTasks ?? (() => jsonResponse(tasksBase)),
    'PATCH /v1/settings/executors': opts.patchExec ?? (() => jsonResponse(execBase)),
    'POST /v1/settings/tasks/reset': () => jsonResponse(tasksBase),
    'POST /v1/settings/executors/reset': () => jsonResponse(execBase),
  });
  render(<TaskTab />);
  return backend;
}

const sent = (requests: RecordedRequest[], method: string, path: string) => requests.filter((r) => r.method === method && r.path === path);
const ready = () => screen.findByTestId('executors-card');
const card = () => within(screen.getByTestId('executors-card'));
const tasksCard = () => within(screen.getByTestId('tasks-card'));

afterEach(cleanup);

describe('scheda Task: sezione tasks', () => {
  it('mostra i valori e salva il parallelismo con la sola modifica fatta', async () => {
    const { requests } = setup();
    await ready();
    const input = tasksCard().getByLabelText(/Task insieme sui provider cloud/) as HTMLInputElement;
    expect(input.value).toBe('2');
    expect(tasksCard().getByRole('button', { name: 'Salva i task' }).hasAttribute('disabled')).toBe(true);
    fireEvent.change(input, { target: { value: '5' } });
    fireEvent.click(tasksCard().getByRole('button', { name: 'Salva i task' }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/tasks')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/tasks')[0].body).toEqual({ fields: { cloud_parallel: 5 } });
  });

  it('un valore fuori da 1-8 non si salva', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.change(tasksCard().getByLabelText(/Task insieme sui provider cloud/), { target: { value: '9' } });
    expect(tasksCard().getByRole('alert').textContent).toContain('da 1 a 8');
    expect(tasksCard().getByRole('button', { name: 'Salva i task' }).hasAttribute('disabled')).toBe(true);
    expect(sent(requests, 'PATCH', '/v1/settings/tasks')).toHaveLength(0);
  });

  it('mostra i tre canali con il loro valore e la loro origine, in italiano', async () => {
    setup();
    await ready();
    const web = tasksCard().getByLabelText('Web UI') as HTMLSelectElement;
    const telegram = tasksCard().getByLabelText('Telegram') as HTMLSelectElement;
    const other = tasksCard().getByLabelText('Altri canali / voce') as HTMLSelectElement;
    expect([web.value, telegram.value, other.value]).toEqual(['auto', 'auto', 'always']);
    expect(Array.from(web.options).map((o) => o.text)).toEqual(['Auto: decide il modello', 'Sempre in background', 'Mai: resta nella chat']);
    expect(tasksCard().getByTestId('origin-delegation_web').textContent).toBe('(predefinito)');
    expect(tasksCard().getByTestId('origin-delegation_other').textContent).toBe('(dalla UI)');
    expect(tasksCard().queryByLabelText('Affida i lavori lunghi a un task')).toBeNull();
  });

  it('la scelta di un canale salva subito, solo quel campo', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.change(tasksCard().getByLabelText('Telegram'), { target: { value: 'never' } });
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/tasks')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/tasks')[0].body).toEqual({ fields: { delegation_telegram: 'never' } });
  });

  it('il valore della UI si riporta al .env con null', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.click(tasksCard().getByRole('button', { name: /Riporta «Altri canali \/ voce» al \.env/ }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/tasks')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/tasks')[0].body).toEqual({ fields: { delegation_other: null } });
  });

  it('un errore 422 dell\'API compare come messaggio', async () => {
    setup({ patchTasks: () => jsonResponse({ detail: "'cloud_parallel' vuole un numero intero tra 1 e 8." }, 422) });
    await ready();
    fireEvent.change(tasksCard().getByLabelText(/Task insieme sui provider cloud/), { target: { value: '5' } });
    fireEvent.click(tasksCard().getByRole('button', { name: 'Salva i task' }));
    expect((await screen.findAllByRole('alert')).some((a) => a.textContent?.includes('vuole un numero intero tra 1 e 8'))).toBe(true);
  });

  it('il ripristino chiede conferma e chiama reset', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.click(tasksCard().getByRole('button', { name: 'Ripristina il .env dei task' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(sent(requests, 'POST', '/v1/settings/tasks/reset')).toHaveLength(1));
    expect(sent(requests, 'POST', '/v1/settings/executors/reset')).toHaveLength(0);
  });
});

describe('scheda Task: agenti esterni', () => {
  it('mostra valori, origini, CLI, tetti del runner e stato; il token è solo "impostato"', async () => {
    setup();
    await ready();
    expect((card().getByLabelText('Indirizzo del runner') as HTMLInputElement).value).toBe('http://runner:8765');
    expect(card().getByTestId('secret-runner_token').textContent).toBe('impostato (da .env)');
    expect(((await card().findByLabelText('Alfa Code')) as HTMLInputElement).checked).toBe(true);
    expect((card().getByLabelText('Gamma') as HTMLInputElement).checked).toBe(false);
    expect(card().getByTestId('runner-status').textContent).toBe('runner raggiungibile');
    expect(card().getByTestId('cap-max_minutes_per_job').textContent).toContain('120');
    const details = card().getByTestId('runner-details').textContent ?? '';
    expect(details).toContain('Alfa Code, Beta Locale.');
    expect(details).toContain('Alfa Code 3');
    expect(document.body.innerHTML).not.toMatch(/value="[^"]*segreto/);
  });

  it('runner non raggiungibile: mostra il motivo', async () => {
    setup({ exec: { ...execBase, status: { runner: { reachable: false, error: 'timeout' } } } });
    await ready();
    expect(card().getByTestId('runner-status').textContent).toBe('runner non raggiungibile');
    expect(card().getByTestId('runner-details').textContent).toContain('timeout');
  });

  it('salva indirizzo, limiti e token in una sola modifica, e svuota il campo del token', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.change(card().getByLabelText('Indirizzo del runner'), { target: { value: 'http://altro:9000' } });
    fireEvent.change(card().getByLabelText(/Minuti al massimo/), { target: { value: '60' } });
    const token = card().getByLabelText('Token del runner') as HTMLInputElement;
    fireEvent.change(token, { target: { value: 'un-token-lungo-abbastanza' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva gli agenti esterni' }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/executors')[0].body).toEqual({
      fields: { runner_url: 'http://altro:9000', max_minutes_per_job: 60 },
      secrets: { runner_token: 'un-token-lungo-abbastanza' },
    });
    await waitFor(() => expect(token.value).toBe(''));
  });

  it('interruttori di sezione e di CLI salvano subito', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.click(card().getByLabelText('Agenti esterni attivi'));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    await waitFor(() => expect((card().getByLabelText('Agenti esterni attivi') as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(await card().findByLabelText('Alfa Code'));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(2));
    const bodies = sent(requests, 'PATCH', '/v1/settings/executors').map((r) => r.body);
    expect(bodies).toEqual([{ fields: { enabled: true } }, { fields: { disabled_clis: ['gamma', 'alfa'] } }]);
  });

  it('riaccendere un agente lo toglie dalle spente', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.click(await card().findByLabelText('Gamma'));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/executors')[0].body).toEqual({ fields: { disabled_clis: [] } });
  });

  it('ogni agente del runner dice cosa sa fare', async () => {
    setup();
    await ready();
    const group = within(card().getByRole('group', { name: 'Agenti ammessi' }));
    await group.findByText('Beta Locale');
    const row = (name: string) => group.getByLabelText(name).closest('div')!.textContent;
    expect(row('Beta Locale')).toBe('Beta Localeesegue comandimodello locale');
    expect(row('Alfa Code')).toBe('Alfa Code');
    expect(row('Gamma')).toBe('Gammanon disponibile sul runner');
  });

  it('i repository approvati: la frase, le caselle e il salvataggio dell\'elenco', async () => {
    const { requests } = setup();
    await ready();
    const group = within(card().getByRole('group', { name: 'Repository approvati' }));
    expect(group.getByText(/il ramo si pubblica sul remoto da solo; il ramo principale mai/)).toBeTruthy();
    const demo = (await group.findByRole('checkbox', { name: 'hackathon/demo' })) as HTMLInputElement;
    expect(demo.checked).toBe(false);
    expect((group.getByRole('checkbox', { name: 'progetti/sito' }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(demo);
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/executors')[0].body).toEqual({ fields: { approved_repos: ['progetti/sito', 'hackathon/demo'] } });
  });

  it('un repository approvato che il runner non ha più si vede, ed esce al primo cambio', async () => {
    const { requests } = setup({ exec: { ...execBase, approved_repos: { value: ['vecchio/uno', 'progetti/sito'], source: 'ui' } } });
    await ready();
    const gone = await card().findByRole('checkbox', { name: /vecchio\/uno/ });
    expect(gone.closest('label')!.textContent).toContain('non è più sul runner');
    fireEvent.click(card().getByRole('checkbox', { name: 'hackathon/demo' }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/executors')[0].body).toEqual({ fields: { approved_repos: ['progetti/sito', 'hackathon/demo'] } });
  });

  it('un salvataggio rifiutato dei repository compare accanto all\'elenco', async () => {
    setup({ patchExec: () => jsonResponse({ detail: 'Repository sconosciuto.' }, 422) });
    await ready();
    const group = within(card().getByRole('group', { name: 'Repository approvati' }));
    fireEvent.click(await group.findByRole('checkbox', { name: 'hackathon/demo' }));
    expect((await group.findByRole('alert')).textContent).toContain('Repository sconosciuto.');
    expect(screen.getAllByRole('alert')).toHaveLength(1);
  });

  it('senza l\'elenco del runner dice perché e quali sono approvati', async () => {
    setup({ repos: () => jsonResponse({ detail: { code: 'runner_unreachable', message: 'x' } }, 502) });
    await ready();
    const group = within(card().getByRole('group', { name: 'Repository approvati' }));
    expect((await group.findByRole('alert')).textContent).toContain('Il runner non risponde');
    expect(group.getByText('Approvati ora: progetti/sito.')).toBeTruthy();
  });

  it('un limite fuori intervallo e un indirizzo senza http non si salvano', async () => {
    setup();
    await ready();
    fireEvent.change(card().getByLabelText(/Lavori insieme in tutto/), { target: { value: '9' } });
    fireEvent.change(card().getByLabelText('Indirizzo del runner'), { target: { value: 'ftp://x' } });
    expect(card().getAllByRole('alert')).toHaveLength(2);
    expect(card().getByRole('button', { name: 'Salva gli agenti esterni' }).hasAttribute('disabled')).toBe(true);
  });

  it('un 422 dell\'API compare accanto al modulo', async () => {
    setup({ patchExec: () => jsonResponse({ detail: "'runner_token' vuole almeno 16 caratteri." }, 422) });
    await ready();
    fireEvent.change(card().getByLabelText('Token del runner'), { target: { value: 'corto' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva gli agenti esterni' }));
    expect((await screen.findAllByRole('alert')).some((a) => a.textContent?.includes('almeno 16 caratteri'))).toBe(true);
  });

  it('senza API_SECRET_KEY il token non si scrive', async () => {
    setup({ exec: { ...execBase, can_store_secrets: false } });
    await ready();
    expect((card().getByLabelText('Token del runner') as HTMLInputElement).disabled).toBe(true);
  });

  it('"Togli" toglie il token della UI; il ripristino chiama reset della sola sezione executors', async () => {
    const withUi = { ...execBase, secrets: { runner_token: { set: true, source: 'ui' as const } } };
    const { requests } = setup({ exec: withUi });
    await ready();
    expect(card().getByTestId('secret-runner_token').textContent).toBe('impostato dalla UI');
    fireEvent.click(card().getByRole('button', { name: /Togli il token del runner/ }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/executors')[0].body).toEqual({ secrets: { runner_token: null } });
    fireEvent.click(card().getByRole('button', { name: 'Ripristina il .env degli agenti esterni' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(sent(requests, 'POST', '/v1/settings/executors/reset')).toHaveLength(1));
  });

  it('"torna al .env" di un campo della UI manda null', async () => {
    const { requests } = setup({ exec: { ...execBase, runner_url: { value: 'http://runner:8765', source: 'ui' } } });
    await ready();
    fireEvent.click(card().getByRole('button', { name: 'Riporta «Indirizzo del runner» al .env' }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/executors')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/executors')[0].body).toEqual({ fields: { runner_url: null } });
  });
});
