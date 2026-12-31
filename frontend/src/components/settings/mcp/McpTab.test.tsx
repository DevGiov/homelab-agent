import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { MCPServer } from '../../../api/mcp';
import type { DefaultMcpSettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { McpTab } from './McpTab';

const OLD = 'http://meta.example.test/mcp';
const NEW = 'http://nuovo.example.test/mcp';

const server: MCPServer = {
  id: 'metamcp',
  name: 'MetaMCP',
  url: OLD,
  enabled: true,
  builtin: true,
  has_token: true,
  status: { ok: true, tool_count: 2, error: null, checked_at: 1 },
};

const base: DefaultMcpSettings = {
  url: { value: OLD, source: 'env' },
  secrets: { api_key: { set: true, source: 'env' } },
  status: { ok: true, tool_count: 2, error: null, key_withheld: false },
  can_store_secrets: true,
};

const fromUi: DefaultMcpSettings = { ...base, url: { value: NEW, source: 'ui' }, secrets: { api_key: { set: true, source: 'ui' } } };

const error = (code: string, message: string) => jsonResponse({ detail: { code, message } }, 409);

function setup(opts: { settings?: DefaultMcpSettings; servers?: MCPServer[]; patch?: (r: RecordedRequest) => Response; test?: unknown } = {}) {
  const settings = opts.settings ?? base;
  const backend = mockBackend({
    'GET /v1/mcp/servers': () => jsonResponse(opts.servers ?? [server]),
    'GET /v1/mcp/tools': () => jsonResponse([]),
    'GET /v1/security/mcp-flows': () => jsonResponse({ scopes: [], default: {} }),
    'GET /v1/settings/metamcp': () => jsonResponse(settings),
    'PATCH /v1/settings/metamcp': opts.patch ?? (() => jsonResponse(settings)),
    'POST /v1/settings/metamcp/reset': () => jsonResponse(base),
    'POST /v1/settings/metamcp/test': () => jsonResponse(opts.test ?? { ok: true, tools: 3, error: null }),
  });
  render(<McpTab />);
  return backend;
}

const sent = (requests: RecordedRequest[], method: string, path: string) => requests.filter((r) => r.method === method && r.path === path);
const form = () => within(screen.getByTestId('default-server-form'));
const address = () => form().getByLabelText('Indirizzo (Streamable HTTP)') as HTMLInputElement;
const key = () => form().getByLabelText('Chiave') as HTMLInputElement;
const open = async () => {
  const button = await screen.findByTitle('Modifica indirizzo e chiave');
  fireEvent.click(button);
  await waitFor(() => expect(address().value).not.toBe(undefined));
  await form().findByTestId('secret-api_key');
  return button;
};
const type = (input: HTMLInputElement, value: string) => fireEvent.change(input, { target: { value } });
const dialog = () => screen.findByRole('alertdialog');
const needsConfirmation = (r: RecordedRequest) => (r.body.confirm ? jsonResponse(fromUi) : error('confirm_required', 'Il server riceve gli argomenti.'));

afterEach(cleanup);

describe('server predefinito nella scheda MCP', () => {
  it('ha «Modifica» ma non si elimina né si spegne, e la chiave è solo "impostata"', async () => {
    setup();
    const button = await open();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(screen.queryByTitle('Elimina server')).toBeNull();
    expect(screen.queryByTitle('Disattiva server')).toBeNull();
    expect(address().value).toBe(OLD);
    expect(document.activeElement).toBe(address());
    expect(key().value).toBe('');
    expect(key().type).toBe('password');
    expect(form().getByTestId('secret-api_key').textContent).toBe('impostata (da .env)');
    expect(form().getByRole('button', { name: /Ripristina il \.env/ }).hasAttribute('disabled')).toBe(true);
    expect(form().getByRole('button', { name: 'Salva' }).hasAttribute('disabled')).toBe(true);
  });

  it('prova la bozza senza salvarla', async () => {
    const { requests } = setup();
    await open();
    type(address(), NEW);
    expect(form().getByText(/legata al suo indirizzo/)).toBeTruthy();
    type(key(), 'sk_mt_bozza');
    fireEvent.click(form().getByRole('button', { name: 'Prova la connessione' }));
    expect((await form().findByRole('status')).textContent).toBe('Il server risponde: 3 tool.');
    expect(sent(requests, 'POST', '/v1/settings/metamcp/test')[0].body).toEqual({ fields: { url: NEW }, secrets: { api_key: 'sk_mt_bozza' } });
    expect(sent(requests, 'PATCH', '/v1/settings/metamcp')).toHaveLength(0);
  });

  it('chiede conferma nel dialogo, poi salva, chiude e rimette il focus su «Modifica»', async () => {
    const { requests } = setup({ patch: needsConfirmation });
    const button = await open();
    const flows = sent(requests, 'GET', '/v1/security/mcp-flows').length;
    type(address(), NEW);
    type(key(), 'sk_mt_nuova');
    fireEvent.submit(screen.getByTestId('default-server-form'));
    const box = await dialog();
    expect(box.textContent).toContain('Il server riceve gli argomenti. Confermi?');
    fireEvent.click(within(box).getByRole('button', { name: 'Conferma' }));
    await waitFor(() => expect(screen.queryByTestId('default-server-form')).toBeNull());
    expect(sent(requests, 'PATCH', '/v1/settings/metamcp').map((r) => r.body)).toEqual([
      { fields: { url: NEW }, secrets: { api_key: 'sk_mt_nuova' } },
      { fields: { url: NEW }, secrets: { api_key: 'sk_mt_nuova' }, confirm: true },
    ]);
    expect(document.activeElement).toBe(button);
    expect(screen.getByText('Server predefinito salvato.')).toBeTruthy();
    // La classificazione dei server si rilegge: può essere tornata al punto di partenza
    await waitFor(() => expect(sent(requests, 'GET', '/v1/security/mcp-flows').length).toBeGreaterThan(flows));
  });

  it('senza la conferma non salva e il modulo resta', async () => {
    const { requests } = setup({ patch: needsConfirmation });
    await open();
    type(address(), NEW);
    fireEvent.click(form().getByRole('button', { name: 'Salva' }));
    fireEvent.click(within(await dialog()).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(sent(requests, 'PATCH', '/v1/settings/metamcp')).toHaveLength(1);
    expect(address().value).toBe(NEW);
  });

  it('mostra il motivo quando la chiave va scritta di nuovo, e quello di un server che non risponde', async () => {
    let answer = error('secret_required', 'Scrivi la chiave di quel server.');
    setup({ patch: () => answer });
    await open();
    type(address(), NEW);
    fireEvent.click(form().getByRole('button', { name: 'Salva' }));
    expect((await form().findByRole('alert')).textContent).toBe('Scrivi la chiave di quel server.');
    answer = jsonResponse({ ...fromUi, status: { ok: false, tool_count: 0, error: 'connessione rifiutata', key_withheld: false } });
    type(key(), 'sk_mt_nuova');
    fireEvent.click(form().getByRole('button', { name: 'Salva' }));
    expect(await screen.findByText('Server predefinito salvato. Il server non risponde: connessione rifiutata')).toBeTruthy();
  });

  it('toglie la chiave salvata e ripristina il .env dopo la conferma', async () => {
    const { requests } = setup({ settings: fromUi });
    await open();
    fireEvent.click(form().getByRole('checkbox', { name: 'Rimuovi la chiave salvata dalla UI' }));
    expect(key().disabled).toBe(true);
    fireEvent.click(form().getByRole('button', { name: 'Prova la connessione' }));
    await form().findByRole('status');
    expect(sent(requests, 'POST', '/v1/settings/metamcp/test')[0].body).toEqual({ secrets: { api_key: null } });

    fireEvent.click(form().getByRole('button', { name: /Ripristina il \.env/ }));
    const box = await dialog();
    expect(box.textContent).toContain('permessi');
    expect(sent(requests, 'POST', '/v1/settings/metamcp/reset')).toHaveLength(0);
    fireEvent.click(within(box).getByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(sent(requests, 'POST', '/v1/settings/metamcp/reset')).toHaveLength(1));
    await waitFor(() => expect(screen.queryByTestId('default-server-form')).toBeNull());
  });

  it('senza indirizzo la scheda resta, per rimetterlo', async () => {
    setup({ servers: [], settings: { ...base, url: { value: '', source: 'ui' }, status: { ok: null, tool_count: 0, error: null, key_withheld: false } } });
    expect(await screen.findByText('Nessun indirizzo')).toBeTruthy();
    expect(screen.queryByTitle('Prova connessione')).toBeNull();
    await open();
    expect(address().value).toBe('');
  });

  it('dice quando la chiave del .env non parte verso questo indirizzo', async () => {
    setup({ settings: { ...base, status: { ...base.status, key_withheld: true } } });
    await open();
    expect(form().getByText(/non viene mandata/)).toBeTruthy();
  });

  it('senza API_SECRET_KEY la chiave non si scrive', async () => {
    setup({ settings: { ...base, can_store_secrets: false } });
    await open();
    expect(key().disabled).toBe(true);
    expect(form().getByText(/API_SECRET_KEY nel \.env/)).toBeTruthy();
  });
});

describe('rischio di un tool', () => {
  it('«Libero» sta fra «Lettura» e «Conferma», è spiegato e si salva', async () => {
    const tool = { name: 'metamcp__accendi', server: 'metamcp', description: 'Accende', enabled: true, risk: 'auto', access: 'execute' };
    const { requests } = mockBackend({
      'GET /v1/mcp/servers': () => jsonResponse([server]),
      'GET /v1/mcp/tools': () => jsonResponse([tool]),
      'GET /v1/security/mcp-flows': () => jsonResponse({ scopes: [], default: {} }),
      'PUT /v1/mcp/tools/metamcp__accendi': () => jsonResponse({ ...tool, risk: 'free' }),
    });
    render(<McpTab />);
    fireEvent.click(await screen.findByRole('button', { name: /Tool \(1\)/ }));
    const select = screen.getByTitle(/^Rischio/) as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(['Automatico', 'Lettura', 'Libero', 'Conferma', 'Bloccato']);
    expect(screen.getByText(/«Libero»: l'agente esegue il tool senza chiedere conferma/)).toBeTruthy();
    fireEvent.change(select, { target: { value: 'free' } });
    await waitFor(() => expect(sent(requests, 'PUT', '/v1/mcp/tools/metamcp__accendi')[0]?.body).toEqual({ enabled: true, risk: 'free' }));
    await waitFor(() => expect(select.value).toBe('free'));
  });
});

const tool = (name: string, description = 'Fa una cosa', server = 'metamcp') => ({ name, server, description, enabled: true, risk: 'auto', access: 'execute' });
const many = (prefix: string, count: number) => Array.from({ length: count }, (_, i) => tool(`${prefix}__azione_${i}`));
const catalog = [...many('scout', 8), ...many('horizon', 4), tool('horizon__trip_plan', 'Pianifica un viaggio'), tool('solo', 'Senza prefisso')];

function withTools(tools: ReturnType<typeof tool>[], servers: MCPServer[] = [server]) {
  const backend = mockBackend({
    'GET /v1/mcp/servers': () => jsonResponse(servers),
    'GET /v1/mcp/tools': () => jsonResponse(tools),
    'GET /v1/security/mcp-flows': () => jsonResponse({ scopes: [], default: {} }),
    'PUT /v1/mcp/tools/horizon__trip_plan': () => jsonResponse({ ...tool('horizon__trip_plan'), risk: 'confirm' }),
  });
  render(<McpTab />);
  return backend;
}

const openList = async (count: number) => fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^Tool \\(${count}\\)`) }));
const groups = () => screen.getAllByRole('button', { name: /\(\d+( di \d+)?\)$/ }).filter((b) => !b.textContent?.startsWith('Tool'));
const choices = () => screen.queryAllByRole('combobox', { name: /^Conferma per / }).map((s) => s.getAttribute('aria-label')?.replace('Conferma per ', ''));
const search = (value: string) => fireEvent.change(screen.getByRole('searchbox', { name: 'Cerca tra i tool' }), { target: { value } });

describe('elenco dei tool di un server', () => {
  it('la riga chiusa dice che cosa c’è dentro', async () => {
    withTools([...catalog.slice(0, 2), { ...tool('scout__spento'), enabled: false }]);
    expect(await screen.findByRole('button', { name: 'Tool (3): conferme e attivazione · 1 disattivati' })).toBeTruthy();
  });

  it('fino a 12 sono tutti in vista, senza ricerca', async () => {
    withTools(catalog.slice(0, 12));
    await openList(12);
    expect(screen.queryByRole('searchbox')).toBeNull();
    expect(choices()).toHaveLength(12);
  });

  it('oltre 12 sono in gruppi chiusi con il conto, e quelli senza prefisso in fondo', async () => {
    const { requests } = withTools(catalog);
    await openList(14);
    expect(groups().map((b) => b.textContent)).toEqual(['horizon(5)', 'scout(8)', 'altri(1)']);
    expect(groups().map((b) => b.getAttribute('aria-expanded'))).toEqual(['false', 'false', 'false']);
    expect(choices()).toEqual([]);
    fireEvent.click(groups()[0]);
    expect(choices()).toHaveLength(5);
    expect(screen.getByText('trip_plan')).toBeTruthy();
    expect(screen.getByRole('checkbox', { name: 'Attivo: horizon__trip_plan' })).toBeTruthy();
    fireEvent.change(screen.getByRole('combobox', { name: 'Conferma per horizon__trip_plan' }), { target: { value: 'confirm' } });
    await waitFor(() => expect(sent(requests, 'PUT', '/v1/mcp/tools/horizon__trip_plan')[0]?.body).toEqual({ enabled: true, risk: 'confirm' }));
    expect(choices()).toHaveLength(5);
    fireEvent.click(groups()[0]);
    expect(choices()).toEqual([]);
  });

  it('senza prefissi resta un elenco solo, con la ricerca', async () => {
    withTools(Array.from({ length: 13 }, (_, i) => tool(`casa__azione_${i}`, 'Fa una cosa', 'casa')), [{ ...server, id: 'casa', builtin: false }]);
    await openList(13);
    expect(screen.getByRole('searchbox', { name: 'Cerca tra i tool' })).toBeTruthy();
    expect(choices()).toHaveLength(13);
  });

  it('la ricerca guarda nome e descrizione, e apre i gruppi che rispondono', async () => {
    withTools(catalog);
    await openList(14);
    search('Horizon PLAN');
    expect(choices()).toEqual(['horizon__trip_plan']);
    expect(groups().map((b) => b.textContent)).toEqual(['horizon(1 di 5)']);
    search('viaggio');
    expect(choices()).toEqual(['horizon__trip_plan']);
    fireEvent.click(groups()[0]);
    expect(choices()).toEqual([]);
    search('azione_1');
    expect(choices()).toEqual(['horizon__azione_1', 'scout__azione_1']);
    search('inesistente');
    expect(screen.getByRole('status').textContent).toBe('Nessun tool corrisponde.');
    search('');
    expect(choices()).toEqual([]);
    expect(groups()).toHaveLength(3);
  });

  it('dalle regole sui dati si apre l’elenco più lungo, con il focus sulla ricerca', async () => {
    const other = { ...server, id: 'casa', name: 'Casa', builtin: false };
    withTools([tool('casa__luce', 'Luce', 'casa'), ...catalog], [other, server]);
    const button = await screen.findByRole('button', { name: "Apri l'elenco dei tool" });
    expect(screen.getByTestId('mcp-flows').textContent).toContain('Se un tool chiede conferma si sceglie sotto');
    fireEvent.click(button);
    expect(document.activeElement).toBe(screen.getByRole('searchbox', { name: 'Cerca tra i tool' }));
    expect(choices()).toEqual([]);
  });

  it('da un elenco corto porta il focus sulla prima scelta', async () => {
    withTools(catalog.slice(0, 3));
    fireEvent.click(await screen.findByRole('button', { name: "Apri l'elenco dei tool" }));
    expect(document.activeElement).toBe(screen.getByRole('combobox', { name: 'Conferma per scout__azione_0' }));
  });

  it('senza tool non c’è niente da aprire', async () => {
    withTools([]);
    await screen.findByTitle('Modifica indirizzo e chiave');
    expect(screen.queryByRole('button', { name: "Apri l'elenco dei tool" })).toBeNull();
  });

  it('spiega tutti i valori con le parole della scelta, nello stesso ordine', async () => {
    withTools(catalog.slice(0, 1));
    await openList(1);
    const values = [...(screen.getByRole('combobox', { name: /^Conferma per/ }) as HTMLSelectElement).options].map((o) => o.textContent);
    const explanation = screen.getByText(/^Server MCP collegati/);
    expect([...explanation.querySelectorAll('strong')].map((e) => e.textContent)).toEqual(values);
  });
});
