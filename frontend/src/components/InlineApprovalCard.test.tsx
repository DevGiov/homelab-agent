// La richiesta di approvazione di un messaggio: scheda compatta finché aspetta, riga sottile quando è decisa. ISS-40: perché non
// si può più decidere (404, 409 già risolta, 410 scaduta) e la scadenza.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/http';
import { APPROVAL_WATCH_MS } from '../hooks/useApprovalWatch';
import { jsonResponse, mockBackend } from '../test/backend';
import { approvalQuestion, closedFromError, closedMessage, formatApprovalDeadline, splitApprovalReasons } from '../utils/approvalCard';
import { InlineApprovalCard, type InlineApprovalCardProps } from './InlineApprovalCard';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const QUESTION = 'Scarico il film «Uno»?';
const hhmm = (iso: string) =>
  new Intl.DateTimeFormat('it-IT', { hour: '2-digit', minute: '2-digit' }).format(new Date(iso));

const card = (props: Partial<InlineApprovalCardProps> = {}) => (
  <InlineApprovalCard requestId="apr_1" toolName="media__download_film" question={QUESTION} argumentsData={{ title: 'Uno' }} {...props} />
);
const button = (name: string | RegExp) => screen.queryByRole('button', { name });
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const row = () => screen.queryByTestId('approval-decided');

function answering(status: number, body: unknown, requestId = 'apr_1') {
  return mockBackend({ [`POST /v1/approvals/${requestId}/resolve`]: () => jsonResponse(body, status) });
}

describe('scheda in attesa', () => {
  it('la domanda, Sì, No e «Altro»; il resto sta sotto «Dettagli», chiuso', () => {
    render(card({ riskReason: 'Modifica dello stato tramite download_film', expiresAt: new Date(Date.now() + 3_600_000).toISOString() }));
    expect(screen.getByTestId('approval-question').textContent).toBe(QUESTION);
    expect(screen.getByTestId('approval-reason').textContent).toBe('Modifica dello stato tramite download_film');
    expect(button('Sì')).toBeTruthy();
    expect(button('No')).toBeTruthy();
    expect(button(/per questa chat/)).toBeNull();
    expect(button(/sempre/)).toBeNull();
    expect(screen.queryByTestId('approval-details')).toBeNull();
    expect(document.body.textContent).not.toContain('apr_1');
    expect(document.body.textContent).not.toContain('media__download_film');

    press('Dettagli');
    const details = screen.getByTestId('approval-details').textContent!;
    expect(details).toContain('media__download_film');
    expect(details).toContain('ID: apr_1');
    expect(details).toContain('"title": "Uno"');
    expect(details).toContain('Scade ');
  });

  it('«Altro» porta «per questa chat» e «sempre», e ognuno manda la sua scelta', async () => {
    for (const [name, action] of [[/per questa chat/, 'approve_thread'], [/sempre/, 'approve_always']] as const) {
      const backend = answering(200, { request_id: 'apr_1', status: 'approved' });
      render(card());
      press('Altro');
      fireEvent.click(screen.getByRole('button', { name }));
      await waitFor(() => expect(backend.requests[0]?.body).toMatchObject({ action }));
      cleanup();
    }
  });

  it('senza la frase del server ne fa una: mai il testo tecnico', () => {
    render(card({ question: undefined, toolName: 'list_demo_widgets' }));
    expect(screen.getByTestId('approval-question').textContent).toBe('Uso list_demo_widgets?');
  });

  it('l\'avviso sul testo venuto da fuori e chi la chiede restano in vista per intero', () => {
    const riskReason =
      'La chiede il dispositivo «Cucina»: può averla detta chiunque sia lì. Azione su una cosa che chiede conferma (luce). ' +
      "La chiede l'automazione «Sera». ATTENZIONE: chi la chiede ha letto contenuto che non hai scritto tu (web). Approva solo se l'azione la vuoi tu.";
    render(card({ riskReason }));
    expect(screen.getByTestId('approval-reason').textContent).toBe('Azione su una cosa che chiede conferma (luce).');
    expect(screen.getAllByTestId('approval-notice').map((n) => n.textContent)).toEqual([
      'La chiede il dispositivo «Cucina»: può averla detta chiunque sia lì.',
      "La chiede l'automazione «Sera». ATTENZIONE: chi la chiede ha letto contenuto che non hai scritto tu (web). Approva solo se l'azione la vuoi tu.",
    ]);
  });

  it('il testo del brief per un agente esterno esce: non è un comando', () => {
    render(card({ toolName: 'start_external_task', commandPreview: 'brief del lavoro' }));
    expect(screen.getByText('Testo che uscirebbe:')).toBeTruthy();
    expect(screen.getByText('brief del lavoro')).toBeTruthy();
    expect(button('Altro')).toBeNull();
  });
});

describe('appena premuto', () => {
  it('diventa subito la riga sottile, senza pulsanti e senza risultato, e non si preme due volte', async () => {
    let answer!: (r: Response) => void;
    const backend = mockBackend({
      'POST /v1/approvals/apr_1/resolve': () => new Promise<Response>((resolve) => (answer = resolve)),
    });
    const onResolved = vi.fn();
    render(card({ onResolved }));
    const yes = screen.getByRole('button', { name: 'Sì' });
    fireEvent.click(yes);
    fireEvent.click(yes);
    fireEvent.click(yes);
    expect(row()!.textContent).toBe('Autorizzato: Scarico il film «Uno»');
    expect(button('Sì')).toBeNull();
    expect(screen.getByRole('button', { name: /^Autorizzato/ }).getAttribute('aria-busy')).toBe('true');

    await waitFor(() => expect(backend.requests).toHaveLength(1));
    await act(async () => answer(jsonResponse({ request_id: 'apr_1', status: 'approved', result: { segreto: 'json' } })));
    expect(backend.requests).toHaveLength(1);
    expect(onResolved).toHaveBeenCalledWith('approve', expect.objectContaining({ status: 'approved' }));
    expect(document.body.textContent).not.toContain('segreto');
    press('Autorizzato: Scarico il film «Uno»');
    expect(screen.getByText('Autorizzato per questa sola chiamata.')).toBeTruthy();
    expect(screen.getByTestId('approval-details').textContent).toContain('ID: apr_1');
  });

  it('No: «Rifiutato»', async () => {
    answering(200, { request_id: 'apr_1', status: 'denied' });
    render(card());
    press('No');
    await waitFor(() => expect(row()!.textContent).toBe('Rifiutato: Scarico il film «Uno»'));
  });

  it('se non passa per un errore temporaneo torna la scheda, con il perché', async () => {
    answering(409, { detail: 'La chat ha un altro turno in corso: fermalo o aspetta che finisca.' });
    const onStale = vi.fn();
    render(card({ onStale, busy: true }));
    press('Sì');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('altro turno'));
    expect(row()).toBeNull();
    expect(button('Sì')).toBeTruthy();
    expect(onStale).not.toHaveBeenCalled();
  });
});

describe('decisa (dal messaggio)', () => {
  it.each([
    ['approved', 'Autorizzato'],
    ['denied', 'Rifiutato'],
    ['expired', 'Scaduta'],
    ['gone', 'Chiusa'],
  ] as const)('%s: una riga «%s», senza pulsanti e senza chiamate', (outcome, label) => {
    const backend = mockBackend({});
    render(card({ decision: { outcome }, onStale: vi.fn() }));
    expect(row()!.textContent).toBe(`${label}: Scarico il film «Uno»`);
    expect(button('Sì')).toBeNull();
    expect(screen.queryByRole('status')).toBeNull();
    expect(backend.requests).toHaveLength(0);
  });

  it('aprendola si legge per cosa vale la scelta', () => {
    render(card({ toolName: 'exec_lxc_command', commandPrefix: 'net:sito.example', decision: { outcome: 'approved', action: 'approve_always' } }));
    press('Autorizzato: Scarico il film «Uno»');
    expect(screen.getByText('Host sito.example aggiunto agli host ammessi (modificabili in Impostazioni > Sicurezza).')).toBeTruthy();
  });
});

describe('risposte di una richiesta che non si può più decidere', () => {
  const clickNo = async (status: number, detail: unknown, onStale = vi.fn()) => {
    const backend = answering(status, { detail });
    render(card({ onStale, busy: true }));
    press('No');
    await waitFor(() => expect(screen.getByRole('status')).toBeTruthy());
    expect(button('Sì')).toBeNull();
    expect(button('No')).toBeNull();
    expect(onStale).toHaveBeenCalledTimes(1);
    return backend;
  };

  it('404: non trovata, «Chiusa»', async () => {
    await clickNo(404, { code: 'not_found', message: "Richiesta 'apr_1' non trovata" });
    expect(row()!.textContent).toContain('Chiusa: ');
    expect(screen.getByRole('status').textContent).toContain('Richiesta non trovata');
  });

  it.each([
    ['approved', 'Autorizzato', '(approvata)'],
    ['denied', 'Rifiutato', '(rifiutata)'],
  ])('409 già risolta (%s): lo stato vero, non la scelta appena premuta', async (action, label, said) => {
    await clickNo(409, { code: 'already_resolved', action, message: '…' });
    expect(row()!.textContent).toContain(`${label}: `);
    expect(screen.getByRole('status').textContent).toContain(said);
  });

  it('410 scaduta, con l\'ora della scadenza', async () => {
    const expires = '2026-11-20T21:38:31+00:00';
    await clickNo(410, { code: 'expired', expires_at: expires, message: '…' });
    expect(row()!.textContent).toContain('Scaduta: ');
    expect(screen.getByRole('status').textContent).toContain(`alle ${hhmm(expires)}: il tool non è stato eseguito`);
  });
});

describe('decisa altrove mentre è a schermo', () => {
  const pending = { request_id: 'apr_1', tool_name: 'x', arguments: {}, thread_id: 't1', mode: null, age_seconds: 1 };

  it('quando il server non la elenca più la conversazione si rilegge, una volta', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
    let listed = [pending];
    const backend = mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: listed }) });
    const onStale = vi.fn();
    render(card({ onStale }));
    const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
    await pass(APPROVAL_WATCH_MS);
    expect(onStale).not.toHaveBeenCalled();
    listed = [];
    await pass(APPROVAL_WATCH_MS);
    expect(onStale).toHaveBeenCalledTimes(1);
    await pass(APPROVAL_WATCH_MS * 3);
    expect(onStale).toHaveBeenCalledTimes(1);
    expect(backend.requests.length).toBeGreaterThan(2);
  });

  it('senza risposta del server la scheda resta', async () => {
    mockBackend({});
    const onStale = vi.fn();
    render(card({ onStale }));
    await act(async () => {});
    expect(onStale).not.toHaveBeenCalled();
    expect(button('Sì')).toBeTruthy();
  });

  it('con un turno in corso non si chiede', async () => {
    const backend = mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: [] }) });
    render(card({ onStale: vi.fn(), busy: true }));
    await act(async () => {});
    expect(backend.requests).toHaveLength(0);
  });
});

describe('scadenza', () => {
  it('nei dettagli finché manca tempo, poi la scheda diventa «Scaduta»', () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] });
    vi.setSystemTime(new Date('2026-11-20T10:00:00'));
    const expires = new Date('2026-11-20T10:10:00').toISOString();
    render(card({ expiresAt: expires }));
    expect(screen.queryByText(/Scade/)).toBeNull();
    press('Dettagli');
    expect(screen.getByText(`Scade alle ${hhmm(expires)}`)).toBeTruthy();
    act(() => { vi.advanceTimersByTime(9 * 60_000); });
    expect(row()).toBeNull();
    act(() => { vi.advanceTimersByTime(2 * 60_000); });
    expect(row()!.textContent).toContain('Scaduta: ');
    expect(screen.getByRole('status').textContent).toContain('Richiesta scaduta');
    expect(button('Sì')).toBeNull();
  });

  it('già scaduta quando compare: la riga, senza chiamate', () => {
    const backend = mockBackend({});
    render(card({ expiresAt: new Date(Date.now() - 60_000).toISOString() }));
    expect(row()!.textContent).toContain('Scaduta: ');
    expect(button('Sì')).toBeNull();
    expect(backend.requests).toHaveLength(0);
  });

  it('decisa: la scadenza passata non conta', () => {
    render(card({ expiresAt: new Date(Date.now() - 60_000).toISOString(), decision: { outcome: 'denied' } }));
    expect(row()!.textContent).toContain('Rifiutato: ');
    expect(screen.queryByText(/Scad/)).toBeNull();
  });

  it('una scadenza non valida non chiude la scheda', () => {
    render(card({ expiresAt: 'domani' }));
    expect(button('Sì')).toBeTruthy();
  });
});

describe('funzioni della scheda', () => {
  it('closedFromError legge il codice, non solo lo stato', () => {
    expect(closedFromError(new ApiError(404, { code: 'not_found' }, 'x'))).toEqual({ code: 'not_found' });
    expect(closedFromError(new ApiError(409, { code: 'already_resolved', action: 'approved' }, 'x')))
      .toEqual({ code: 'already_resolved', action: 'approved' });
    expect(closedFromError(new ApiError(410, { code: 'expired', expires_at: '2026-11-20T21:38:31+00:00' }, 'x')))
      .toEqual({ code: 'expired', expiresAt: '2026-11-20T21:38:31+00:00' });
    expect(closedFromError(new ApiError(410, 'Richiesta scaduta', 'x'))).toEqual({ code: 'expired', expiresAt: null });
    expect(closedFromError(new ApiError(409, 'turno in corso', 'x'))).toBeNull();
    expect(closedFromError(new ApiError(500, { code: 'expired' }, 'x'))).toEqual({ code: 'expired', expiresAt: null });
    expect(closedFromError(new Error('rete'))).toBeNull();
  });

  it('formatApprovalDeadline: prima e dopo la scadenza, e un altro giorno con la data', () => {
    const now = new Date('2026-11-20T10:00:00');
    const later = new Date('2026-11-20T10:30:00').toISOString();
    expect(formatApprovalDeadline(later, now)).toEqual({ label: `Scade alle ${hhmm(later)}`, expired: false });
    expect(formatApprovalDeadline(later, new Date('2026-11-20T10:30:00'))?.expired).toBe(true);
    expect(formatApprovalDeadline(new Date('2026-11-21T00:20:00').toISOString(), now)?.label).toMatch(/^Scade il 21 nov alle /);
    expect(formatApprovalDeadline('non una data', now)).toBeNull();
  });

  it('closedMessage: scaduta senza una data leggibile', () => {
    expect(closedMessage({ code: 'expired', expiresAt: null }, new Date())).toBe(
      "Richiesta scaduta: il tool non è stato eseguito. Chiedi di nuovo all'agente se serve ancora.");
    expect(closedMessage({ code: 'already_resolved', action: 'boh' }, new Date())).toBe(
      'Richiesta già risolta. Non accetta altre decisioni.');
  });

  it('la domanda senza la frase del server', () => {
    const base = { toolName: 'exec_lxc_command' };
    expect(approvalQuestion({ ...base, argumentsData: { command: 'ls' } })).toBe('Eseguo questo comando?');
    expect(approvalQuestion({ ...base, argumentsData: { code: '1' } })).toBe('Eseguo questo codice?');
    expect(approvalQuestion({ ...base, commandPrefix: 'net:sito.example' })).toBe('Mi collego a sito.example?');
  });

  it('l\'avviso di un\'uscita di dati dopo contenuto esterno si separa dal motivo', () => {
    expect(splitApprovalReasons('Dati private verso search:web. Il turno ha letto contenuto non attendibile (web): serve conferma.')).toEqual({
      reasons: ['Dati private verso search:web.'],
      notices: ['Il turno ha letto contenuto non attendibile (web): serve conferma.'],
      dataExit: null,
    });
  });
});

// W8, punto 3: una scheda sola quando la chiamata chiede il tool e l'uscita di dati
describe('scheda unica per il tool e l\'uscita di dati', () => {
  const both =
    'Scrive `note.md` nel progetto `progetto-finto` (commit e push nel repository dei progetti)\n' +
    'Uscita di dati: Dati private (memoria:profilo) verso projects:files, che ammette al massimo internal.';

  it('mostra l\'uscita di dati e dice che il Sì vale per entrambi', () => {
    render(card({ toolName: 'project_write_file', riskReason: both }));
    expect(screen.getByTestId('approval-reason').textContent).toContain('Scrive `note.md`');
    expect(screen.getByTestId('data-exit-reason').textContent).toContain('verso projects:files');
    expect(screen.getByTestId('data-exit-reason').textContent).toContain('solo per questa chat');
    press('Altro');
    // "Sempre" resta: vale per il tool
    expect(button(/sempre/)).toBeTruthy();
  });

  it('senza righe vuote né motivi', () => {
    render(card({ riskReason: '\n' }));
    expect(screen.queryByTestId('data-exit-reason')).toBeNull();
    expect(screen.queryByTestId('approval-reason')).toBeNull();
  });
});
