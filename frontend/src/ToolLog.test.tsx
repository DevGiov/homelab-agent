import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from './api/chat';
import { jsonResponse, mockBackend } from './test/backend';
import { ToolLog } from './ToolLog';

describe('ToolLog: pulsante del pannello compresso', () => {
  beforeEach(() => {
    mockBackend({}, [[/.*/, () => jsonResponse({ pending: [] })]]);
  });
  afterEach(cleanup);

  const toggle = () => screen.getByRole('button', { name: "Diagnostica dell'agente" });

  it('compresso ha un nome, aria-expanded falso, e impila icona e freccia nella striscia', () => {
    const onToggle = vi.fn();
    render(<ToolLog isOpen={false} onToggle={onToggle} />);
    const button = toggle();
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(button.className.split(/\s+/)).toEqual(expect.arrayContaining(['md:flex-col', 'md:justify-center']));
    // Il testo resta per gli screen reader, fuori dalla larghezza della striscia
    expect(screen.getByText("Diagnostica dell'agente").className).toBe('sr-only');
    expect(button.parentElement!.className.split(/\s+/)).toEqual(expect.arrayContaining(['md:p-0', 'md:h-14']));
    fireEvent.click(button);
    expect(onToggle).toHaveBeenCalledOnce();
  });

  it('aperto mostra il titolo in riga con aria-expanded vero', () => {
    render(<ToolLog isOpen onToggle={() => {}} />);
    const button = toggle();
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(button.className.split(/\s+/)).not.toContain('md:flex-col');
    expect(screen.getByText("Diagnostica dell'agente").className).not.toContain('sr-only');
  });
});

describe('ToolLog: approvazioni e modalità', () => {
  afterEach(cleanup);

  it('un\'approvazione decisa dal pannello arriva a onApprovalResolved (la chat si aggancia)', async () => {
    const resolution = { request_id: 'apr_9', status: 'approved', resumed: true, thread_id: 't1' };
    mockBackend({
      'GET /v1/approvals': () => jsonResponse({ pending: [{ request_id: 'apr_9', tool_name: 'restart_demo', arguments: {}, thread_id: 't1', mode: 'act', age_seconds: 1 }] }),
      'POST /v1/approvals/apr_9/resolve': () => jsonResponse(resolution),
    });
    const onApprovalResolved = vi.fn();
    render(<ToolLog isOpen onToggle={() => {}} currentThreadId="t1" onApprovalResolved={onApprovalResolved} />);
    fireEvent.click(await screen.findByRole('button', { name: /Sì/ }));
    await vi.waitFor(() => expect(onApprovalResolved).toHaveBeenCalledWith('apr_9', 'approve', resolution));
  });

  it('modalità e metriche vengono dallo stesso messaggio: il turno in corso non mostra la modalità del turno prima', () => {
    mockBackend({}, [[/.*/, () => jsonResponse({ pending: [] })]]);
    const old: FormattedMessage = { id: 'a1', sender: 'assistant', content: 'x', timestamp: '10:00', mode: 'act', metrics: { total_tokens: 111 } };
    const live: FormattedMessage = { id: 'a2', sender: 'assistant', content: '', timestamp: '10:01' };
    const { rerender } = render(<ToolLog isOpen onToggle={() => {}} mode="act" messages={[old, live]} />);
    expect(screen.queryByText('act')).toBeNull();

    rerender(<ToolLog isOpen onToggle={() => {}} mode="act" messages={[old, { ...live, mode: 'ask' }]} />);
    expect(screen.getByText('ask')).toBeTruthy();
  });
});
