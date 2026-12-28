// Le richieste che valgono una volta sola (cose protette): solo sì o no, con un conto alla rovescia che non dipende
// dall'orologio del browser.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../test/backend';
import { ApprovalsPanel } from './ApprovalsPanel';
import { ApprovalsTab } from './automations/ApprovalsTab';
import { InlineApprovalCard, type InlineApprovalCardProps } from './InlineApprovalCard';

const SERVER_NOW = new Date('2026-12-10T12:00:00Z').getTime();
const PREFIX = 'once:thing:home_assistant/lock.portone#unlock';
const SENTENCE = 'Sblocca: Portone (Atrio)';
const at = (seconds: number) => new Date(SERVER_NOW + seconds * 1000).toISOString();

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  vi.setSystemTime(SERVER_NOW);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const pass = async (seconds: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(seconds * 1000);
  });
};

const item = (request_id: string, age_seconds = 0) => ({
  request_id, tool_name: 'things_act', arguments: { id: 'home_assistant/lock.portone', action: 'unlock' }, thread_id: 't1',
  mode: 'act', age_seconds, command_preview: SENTENCE, command_prefix: PREFIX,
});

function card(requestId: string, { age = 0, pending = true, ...props }: Partial<InlineApprovalCardProps> & { age?: number; pending?: boolean } = {}, resolve?: () => Response) {
  const backend = mockBackend({
    'GET /v1/approvals': () => jsonResponse({ pending: pending ? [item(requestId, age)] : [] }),
    ...(resolve && { [`POST /v1/approvals/${requestId}/resolve`]: resolve }),
  });
  const element = (
    <InlineApprovalCard requestId={requestId} toolName="things_act" commandPrefix={PREFIX} commandPreview={SENTENCE}
      argumentsData={{ id: 'home_assistant/lock.portone', action: 'unlock' }} expiresAt={at(120)} {...props} />
  );
  return { ...backend, element, ...render(element) };
}

const yes = () => screen.queryByRole('button', { name: 'Sì' });
const no = () => screen.queryByRole('button', { name: 'No' });
const countdown = () => screen.queryByRole('timer')?.textContent ?? null;

describe('scheda di un lavoro per un agente esterno', () => {
  it('chiede ogni volta: niente "in questa chat" e "sempre"', async () => {
    card('apr_external', { toolName: 'start_external_task', commandPrefix: undefined, commandPreview: 'brief', argumentsData: { cli: 'claude', repo: 'progetti/x' } });
    await pass(0);
    expect(yes()).not.toBeNull();
    expect(no()).not.toBeNull();
    expect(screen.queryByRole('button', { name: /Altro|questa chat|sempre/ })).toBeNull();
  });
});

describe('scheda di una cosa protetta', () => {
  it('la frase al posto degli argomenti, che stanno dietro «Dettagli»', async () => {
    card('apr_sentence');
    await pass(0);
    expect(screen.getByTestId('thing-sentence').textContent).toBe(SENTENCE);
    expect(document.body.textContent).not.toContain('lock.portone');
    expect(document.body.textContent).not.toContain('things_act');
    fireEvent.click(screen.getByRole('button', { name: 'Dettagli' }));
    expect(document.body.textContent).toContain('"id": "home_assistant/lock.portone"');
  });

  it('solo sì o no: né «in questa chat» né «sempre»', async () => {
    card('apr_two');
    await pass(0);
    expect(yes()).toBeTruthy();
    expect(no()).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Altro' })).toBeNull();
    expect(screen.queryByText(/questa chat/)).toBeNull();
    expect(screen.queryByText(/sempre/)).toBeNull();
  });

  it('il conto alla rovescia arriva a scaduta, e i pulsanti spariscono', async () => {
    card('apr_count');
    await pass(0);
    expect(countdown()).toBe('Scade tra 2:00');
    await pass(61);
    expect(countdown()).toBe('Scade tra 0:59');
    await pass(58);
    expect(countdown()).toBe('Scade tra 0:01');
    expect(yes()).toBeTruthy();
    await pass(1);
    expect(countdown()).toBeNull();
    expect(yes()).toBeNull();
    expect(no()).toBeNull();
    expect(screen.getByRole('status').textContent).toContain('Richiesta scaduta');
  });

  it.each([
    ['avanti', 3600],
    ['indietro', -3600],
  ])('con l\'orologio del browser un\'ora %s restano due minuti e i pulsanti', async (_, skew) => {
    vi.setSystemTime(SERVER_NOW + skew * 1000);
    card(`apr_skew_${skew}`);
    await pass(0);
    expect(countdown()).toBe('Scade tra 2:00');
    expect(yes()).toBeTruthy();
    await pass(30);
    expect(countdown()).toBe('Scade tra 1:30');
    // Anche se l'orologio viene rimesso a posto a metà, il conto non salta
    vi.setSystemTime(SERVER_NOW);
    await pass(1);
    expect(countdown()).toBe('Scade tra 1:29');
  });

  it('ridisegnata da capo non ricomincia il conto', async () => {
    const first = card('apr_again');
    await pass(50);
    first.unmount();
    render(first.element);
    await pass(0);
    expect(countdown()).toBe('Scade tra 1:10');
  });

  it('il server dice da quanto esiste: una scheda ripresa dalla cronologia non riparte da due minuti', async () => {
    card('apr_old_history', { age: 100 });
    await pass(0);
    expect(countdown()).toBe('Scade tra 0:20');
  });

  it('se il server non la elenca più, niente pulsanti', async () => {
    card('apr_gone', { pending: false });
    await pass(0);
    expect(yes()).toBeNull();
    expect(screen.getByRole('status').textContent).toBe('Questa richiesta non è più in attesa: è scaduta o è già stata decisa.');
  });

  it('403 needs_screen: la frase del server', async () => {
    const message = 'Questa azione si approva solo dalla Web UI o dai pulsanti di un canale.';
    card('apr_screen', {}, () => jsonResponse({ detail: { code: 'needs_screen', message } }, 403));
    await pass(0);
    fireEvent.click(yes()!);
    await pass(0);
    expect(screen.getByRole('alert').textContent).toBe(message);
    expect(yes()).toBeTruthy();
  });

  it('410: la frase del server, e i pulsanti spariscono', async () => {
    const message = "Richiesta 'apr_late' scaduta: il tool non è stato eseguito";
    card('apr_late', {}, () => jsonResponse({ detail: { code: 'expired', message } }, 410));
    await pass(0);
    fireEvent.click(yes()!);
    await pass(0);
    expect(screen.getByRole('status').textContent).toBe(message);
    expect(yes()).toBeNull();
    expect(no()).toBeNull();
  });

  it('confermata: il conto sparisce e resta la riga', async () => {
    card('apr_done', {}, () => jsonResponse({ request_id: 'apr_done', status: 'approved' }));
    await pass(0);
    fireEvent.click(yes()!);
    await pass(0);
    expect(countdown()).toBeNull();
    const row = screen.getByRole('button', { name: `Autorizzato: ${SENTENCE}` });
    fireEvent.click(row);
    expect(screen.getByText('Confermata: vale per questa sola volta.')).toBeTruthy();
  });

  it('decisa dal server: una riga, senza conto e senza chiedere', async () => {
    const { requests } = card('apr_past', { decision: { outcome: 'expired' } });
    await pass(0);
    expect(screen.getByTestId('approval-decided').textContent).toBe(`Scaduta: ${SENTENCE}`);
    expect(countdown()).toBeNull();
    expect(requests).toHaveLength(0);
  });

  it('una cosa «Con conferma» ha le quattro scelte, senza il nome tecnico del permesso', async () => {
    const { requests } = card('apr_confirm', { commandPrefix: 'thing:home_assistant/switch.forno#turn_on', expiresAt: at(3600) });
    await pass(0);
    expect(yes()).toBeTruthy();
    expect(no()).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Altro' }));
    expect(screen.getByRole('button', { name: 'Sì, per questa chat' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Sì, sempre' })).toBeTruthy();
    expect(document.body.textContent).not.toContain('thing:');
    expect(countdown()).toBeNull();
    expect(requests).toHaveLength(0);
  });
});

// Il motivo dice chi chiede: un dispositivo, un'automazione. Non si taglia e non si nasconde
const REASON = 'Cosa protetta: serve la tua conferma ogni volta, da uno schermo ed entro 2 minuti. La chiede il dispositivo «Cucina» (cucina).';

/** Il testo è a schermo per intero: né lui né ciò che lo contiene lo tagliano. */
function expectWhole(text: string) {
  const element = screen.getByText(text);
  for (let node: Element | null = element; node; node = node.parentElement) {
    expect(node.className).not.toMatch(/\b(truncate|line-clamp-\d+)\b/);
  }
  expect(element.closest('details, pre')).toBeNull();
}

describe('motivo di un\'azione in casa', () => {
  it('sulla scheda è per intero, senza aprire «Dettagli»', async () => {
    card('apr_reason_card', { riskReason: REASON });
    await pass(0);
    expectWhole(REASON);
  });

  it('nel pannello è per intero', async () => {
    mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: [{ ...item('apr_reason_panel'), risk_reason: REASON }] }) });
    render(<ApprovalsPanel threadId="t1" />);
    await pass(0);
    expectWhole(REASON);
  });

  it('nelle automazioni è per intero', async () => {
    mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: [item('apr_reason_tab')] }) });
    const approval = { request_id: 'apr_reason_tab', run_id: 'run_1', tool_name: 'things_act', command_preview: SENTENCE, command_prefix: PREFIX, risk_reason: REASON, status: 'pending', created_at: at(0), expires_at: at(120) };
    render(<ApprovalsTab approvals={[approval]} notify={() => {}} reload={() => {}} />);
    await pass(0);
    expectWhole(REASON);
  });
});

describe('pannello delle approvazioni', () => {
  it('solo «Sì» e «No», il conto secondo l\'età detta dal server, poi «Scaduta»', async () => {
    mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: [item('apr_panel', 110)] }) });
    vi.setSystemTime(SERVER_NOW + 3_600_000);
    render(<ApprovalsPanel threadId="t1" />);
    await pass(0);
    expect(countdown()).toBe('Scade tra 0:10');
    expect(screen.getByText(SENTENCE)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Sì' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Sempre' })).toBeNull();
    fireEvent.click(screen.getByText('Dettagli'));
    expect(screen.queryByRole('button', { name: 'Approva per tutta questa chat' })).toBeNull();
    expect(document.body.textContent).toContain('"action": "unlock"');
    await pass(9.5);
    expect(screen.queryByRole('button', { name: 'Sì' })).toBeTruthy();
    await pass(0.5);
    expect(screen.queryByRole('button', { name: 'Sì' })).toBeNull();
    expect(screen.getByRole('status').textContent).toBe('Scaduta');
  });

  it('un rifiuto del server si legge', async () => {
    const message = 'Questa azione si approva solo dalla Web UI o dai pulsanti di un canale.';
    mockBackend({
      'GET /v1/approvals': () => jsonResponse({ pending: [item('apr_panel_403')] }),
      'POST /v1/approvals/apr_panel_403/resolve': () => jsonResponse({ detail: { code: 'needs_screen', message } }, 403),
    });
    render(<ApprovalsPanel threadId="t1" />);
    await pass(0);
    fireEvent.click(screen.getByRole('button', { name: 'Sì' }));
    await pass(0);
    expect(screen.getByRole('alert').textContent).toBe(message);
  });
});

describe('approvazioni delle automazioni', () => {
  const run = (request_id: string) => ({
    request_id, run_id: 'run_1', step_run_id: 's1', tool_name: 'things_act', arguments: { action: 'unlock' }, command_preview: SENTENCE,
    command_prefix: PREFIX, status: 'pending', created_at: at(0), expires_at: at(120),
  });

  it('conto dalla durata detta dal server, e allo zero non si decide più', async () => {
    mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: [item('apr_run', 90)] }) });
    vi.setSystemTime(SERVER_NOW - 3_600_000);
    render(<ApprovalsTab approvals={[run('apr_run')]} notify={() => {}} reload={() => {}} />);
    await pass(0);
    expect(screen.getByText(SENTENCE)).toBeTruthy();
    expect(countdown()).toBe('Scade tra 0:30');
    expect(screen.getByRole('button', { name: /Approva/ })).toBeTruthy();
    await pass(30);
    expect(screen.queryByRole('button', { name: /Approva/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Nega/ })).toBeNull();
    expect(screen.getByRole('status').textContent).toContain('Scaduta');
  });
});
