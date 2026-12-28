import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AutoReview } from '../../api/security';
import { InlineApprovalCard } from '../InlineApprovalCard';
import { AutoReviewNote } from './AutoReviewNote';

afterEach(cleanup);

const review = (extra: Partial<AutoReview> = {}): AutoReview => ({
  decision: 'approve',
  reason: 'Lettura di un host noto, richiesta dall\'utente.',
  rule: null,
  phase: 'shadow',
  model: 'demo-model',
  class: 'web_read',
  ...extra,
});

describe('parere del revisore sulla scheda di approvazione', () => {
  it('in fase ombra dice cosa avrebbe fatto, con il motivo', () => {
    render(<AutoReviewNote review={review()} />);
    expect(screen.getByTestId('auto-review').textContent).toContain("Il revisore avrebbe: approvato — Lettura di un host noto, richiesta dall'utente.");
    expect(screen.getByTestId('auto-review').textContent).toContain('la decisione resta tua');
  });

  it.each([
    ['deny', 'rifiutato'],
    ['ask', 'chiesto'],
  ] as const)('in fase ombra con decisione %s', (decision, word) => {
    render(<AutoReviewNote review={review({ decision, reason: 'Motivo di prova' })} />);
    expect(screen.getByTestId('auto-review').textContent).toContain(`Il revisore avrebbe: ${word} — Motivo di prova`);
  });

  it('con la fase attiva e decisione ask il revisore chiede a te', () => {
    render(<AutoReviewNote review={review({ phase: 'on', decision: 'ask', reason: 'Scrive fuori dalla cartella del progetto.' })} />);
    const text = screen.getByTestId('auto-review').textContent;
    expect(text).toContain('Il revisore chiede a te: Scrive fuori dalla cartella del progetto.');
    expect(text).not.toContain('avrebbe');
  });

  it("con la fase attiva un rifiuto dice perché l'azione è ferma e che si può approvare comunque", () => {
    render(<AutoReviewNote review={review({ phase: 'on', decision: 'deny', reason: 'Nessuno ha nominato quel container.' })} />);
    const text = screen.getByTestId('auto-review').textContent;
    expect(text).toBe("Il revisore l'ha fermata: Nessuno ha nominato quel container.Puoi approvarla comunque.");
    expect(screen.getByTestId('auto-review').className).toContain('rose');
  });

  it('tollera campi mancanti: niente parere, niente decisione riconosciuta, niente motivo', () => {
    const { container, rerender } = render(<AutoReviewNote review={null} />);
    expect(container.textContent).toBe('');
    rerender(<AutoReviewNote review={{ reason: 'solo il motivo' }} />);
    expect(container.textContent).toBe('');
    rerender(<AutoReviewNote review={{ decision: 'ask' }} />);
    expect(screen.getByTestId('auto-review').textContent).toContain('Il revisore chiede a te');
  });

  it('la scheda di approvazione lo mostra solo se la richiesta lo porta', () => {
    const { rerender } = render(<InlineApprovalCard requestId="apr_1" toolName="http_get" riskReason="Host non ammesso" autoReview={review()} />);
    expect(screen.queryByTestId('auto-review')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Dettagli' }));
    expect(screen.getByTestId('auto-review').textContent).toContain('Il revisore avrebbe: approvato');
    expect(screen.getByTestId('approval-reason').textContent).toBe('Host non ammesso');
    rerender(<InlineApprovalCard requestId="apr_1" toolName="http_get" riskReason="Host non ammesso" />);
    expect(screen.queryByTestId('auto-review')).toBeNull();
  });
});
