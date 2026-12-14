import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { ExecutionTraceViewer } from './ExecutionTraceViewer';

describe('ExecutionTraceViewer: intestazione compressa', () => {
  afterEach(cleanup);
  const trace = [1, 2, 3].map((i) => ({ step_id: `s${i}`, tool_name: `strumento_${i}`, status: 'success' }));

  it('la pillola dei tool resta su una riga e la scritta Mostra cede per prima nei pulsanti stretti', () => {
    render(<ExecutionTraceViewer reasoning="Ragionamento di prova" trace={trace} />);
    const header = screen.getByRole('button', { expanded: false });
    const pill = screen.getByText(/3 tool eseguiti/);
    expect(pill.className.split(/\s+/)).toEqual(expect.arrayContaining(['whitespace-nowrap', 'shrink-0']));
    // Container query sul pulsante: la larghezza che conta è la sua, nel messaggio o nel pannello della diagnostica
    expect(header.className.split(/\s+/)).toContain('@container');
    expect(screen.getByText('Mostra').className.split(/\s+/)).toEqual(expect.arrayContaining(['hidden', '@xs:inline']));
    // Lo stato tra parentesi solo nei pulsanti larghi (28rem): sotto basta la scritta Mostra o Nascondi
    expect(screen.getByText('(compresso)').className.split(/\s+/)).toEqual(expect.arrayContaining(['hidden', '@md:inline']));
  });
});

describe('ExecutionTraceViewer: decisioni del revisore', () => {
  afterEach(cleanup);

  it('un passo approvato in automatico ha il badge e il motivo', () => {
    render(
      <ExecutionTraceViewer
        initialCollapsed={false}
        trace={[{ step_id: 1, tool_name: 'http_get', output: 'ok', auto_approved: { reason: 'Lettura di un host noto.', class: 'web_read' } }]}
      />
    );
    const badge = screen.getByTestId('auto-approved');
    expect(badge.textContent).toBe('Approvato in automatico');
    expect(badge.getAttribute('title')).toBe('Lettura di un host noto.');
    expect(screen.getByTestId('auto-approved-reason').textContent).toContain('Lettura di un host noto.');
    expect(screen.queryByTestId('auto-denied')).toBeNull();
    expect(screen.getByText('OK')).toBeTruthy();
  });

  it('una chiamata rifiutata dal revisore appare come passo non eseguito, con il motivo', () => {
    render(
      <ExecutionTraceViewer
        initialCollapsed={false}
        trace={[{ step_id: 2, tool_name: 'proxmox-mcp__stop_container', auto_denied: { reason: 'Ferma un container che nessuno ha nominato.' } }]}
      />
    );
    expect(screen.getByTestId('auto-denied').textContent).toBe('Rifiutato dal revisore');
    expect(screen.getByTestId('auto-denied-reason').textContent).toContain('Ferma un container che nessuno ha nominato.');
    expect(screen.getByText('NON ESEGUITO')).toBeTruthy();
    expect(screen.queryByText('OK')).toBeNull();
    expect(screen.queryByTestId('auto-approved')).toBeNull();
  });

  it('senza i campi del revisore nessun badge', () => {
    render(<ExecutionTraceViewer initialCollapsed={false} trace={[{ step_id: 3, tool_name: 'list_demo_widgets' }]} />);
    expect(screen.queryByTestId('auto-approved')).toBeNull();
    expect(screen.queryByTestId('auto-denied')).toBeNull();
  });

  it('tollera un auto_approved senza motivo', () => {
    render(<ExecutionTraceViewer initialCollapsed={false} trace={[{ step_id: 4, tool_name: 'http_get', auto_approved: { class: 'web_read' } as never }]} />);
    expect(screen.getByTestId('auto-approved')).toBeTruthy();
    expect(screen.queryByTestId('auto-approved-reason')).toBeNull();
  });
});

describe('ExecutionTraceViewer: note di avanzamento (ISS-64)', () => {
  afterEach(cleanup);

  it('ogni passo mostra la nota scritta dal modello prima delle sue chiamate, una volta sola per passo', () => {
    render(
      <ExecutionTraceViewer
        initialCollapsed={false}
        trace={[
          { step_id: 1, tool_name: 'list_events', note: 'Guardo il calendario di domani.' },
          { step_id: 1, tool_name: 'get_weather', note: 'Guardo il calendario di domani.' },
          { step_id: 2, tool_name: 'create_event', note: 'Aggiungo la cena.' },
          { step_id: 3, tool_name: 'send_message' },
        ]}
      />
    );
    expect(screen.getAllByTestId('trace-note').map((n) => n.textContent)).toEqual(['Guardo il calendario di domani.', 'Aggiungo la cena.']);
  });

  it('senza note la traccia è quella di prima', () => {
    render(<ExecutionTraceViewer initialCollapsed={false} trace={[{ step_id: 1, tool_name: 'list_events' }]} />);
    expect(screen.queryByTestId('trace-note')).toBeNull();
  });
});
