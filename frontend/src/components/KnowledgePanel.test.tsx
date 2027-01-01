import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { KbDocument } from '../api/kb';
import { jsonResponse, mockBackend } from '../test/backend';
import { KnowledgePanel } from './KnowledgePanel';

const scan = (reading?: KbDocument['reading']): KbDocument => ({ filename: 'bolletta.pdf', chunks: 2, sensitivity: 'private', reading });

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('documenti scansionati', () => {
  it('dice a che punto è la lettura e la segue finché finisce', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const answers = [scan({ total: 3, pending: 2, failed: 0, waiting: '' }), scan({ total: 3, pending: 1, failed: 0, waiting: 'c\'è una chiamata a voce in corso' }), scan()];
    let asked = 0;
    mockBackend({ 'GET /v1/kb/documents': () => jsonResponse({ documents: [answers[Math.min(asked++, 2)]] }) });
    render(<KnowledgePanel />);

    expect(await screen.findByText(/Lette 1 di 3 pagine/)).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(4100));
    expect(await screen.findByText(/Lette 2 di 3 pagine, in attesa: c'è una chiamata/)).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(4100));
    expect(screen.queryByText(/Lette/)).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(asked).toBe(3); // finita la lettura non si chiede più
  });

  it('le pagine non riuscite si riprovano', async () => {
    const { requests } = mockBackend({
      'GET /v1/kb/documents': () => jsonResponse({ documents: [scan({ total: 3, pending: 0, failed: 1, waiting: '' })] }),
      'POST /v1/kb/documents/bolletta.pdf/read': () => jsonResponse({ pages_to_read: 1 }),
    });
    render(<KnowledgePanel />);
    expect(await screen.findByText(/1 pagina non letta/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Riprova' }));
    await vi.waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
  });

  it('una foto si carica, con il nome nuovo se quello era già preso', async () => {
    mockBackend({
      'GET /v1/kb/documents': () => jsonResponse({ documents: [] }),
      'POST /v1/kb/documents': () => jsonResponse({ status: 'ingested', filename: 'image (2).jpg', chunks_indexed: 0, pages_to_read: 1 }),
    });
    render(<KnowledgePanel />);
    fireEvent.change(screen.getByLabelText('Carica un documento'), { target: { files: [new File(['x'], 'image.jpg', { type: 'image/jpeg' })] } });
    expect((await screen.findByRole('status')).textContent).toMatch(/Caricato come «image \(2\)\.jpg»: 1 pagina da leggere/);
  });
});
