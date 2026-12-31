import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { MCPTool } from '../../../api/mcp';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { McpFlowsSection } from './McpFlowsSection';

afterEach(cleanup);

const tools = ['mappe__world_query', 'mappe__trip_plan', 'negozi__search'].map((name) => ({ name }) as MCPTool);
const rule = (scope: string, result_label: string, clearance: string) => ({ scope, result_label, result_untrusted: false, clearance });

function setup(scopes: ReturnType<typeof rule>[]) {
  const table = [...scopes];
  const backend = mockBackend({
    'GET /v1/security/mcp-flows': () => jsonResponse({ scopes: table, default: {} }),
    'PUT /v1/security/mcp-flows/mappe__world_query': (r) => {
      table.push({ scope: 'mappe__world_query', ...r.body });
      return jsonResponse(table.at(-1));
    },
    'DELETE /v1/security/mcp-flows/mappe__world_query': () => {
      table.pop();
      return jsonResponse({ removed: 'mappe__world_query' });
    },
  });
  const notify = vi.fn();
  render(<McpFlowsSection tools={tools} notify={notify} />);
  return { ...backend, notify };
}

const row = (scope: string) => within(screen.getByText(scope).parentElement as HTMLElement);
const results = (scope: string) => screen.getByLabelText(`Etichetta dei risultati di ${scope}`) as HTMLSelectElement;

describe('McpFlowsSection', () => {
  it('dà a un solo strumento una regola sua, che parte da quella del server, e la toglie', async () => {
    const { requests, notify } = setup([rule('mappe', 'private', 'private')]);
    const choose = await screen.findByLabelText('Regola per un solo strumento');
    await waitFor(() => expect(results('mappe').value).toBe('private'));
    expect(screen.queryByLabelText('Etichetta dei risultati di mappe__world_query')).toBeNull();

    fireEvent.change(choose, { target: { value: 'mappe__world_query' } });
    expect(row('mappe__world_query').getByText('da salvare')).toBeTruthy();
    expect((screen.getByLabelText('Etichetta più alta degli argomenti di mappe__world_query') as HTMLSelectElement).value).toBe('private');
    expect(within(choose).queryByText('mappe__world_query')).toBeNull();
    // Finché non si salva non è cambiato niente
    expect(requests.some((r) => r.method === 'PUT')).toBe(false);

    fireEvent.change(results('mappe__world_query'), { target: { value: 'public' } });
    fireEvent.click(row('mappe__world_query').getByTitle('Salva la classificazione'));
    await waitFor(() => expect(notify).toHaveBeenCalledWith('success', "Regola di 'mappe__world_query' salvata."));
    expect(requests.find((r) => r.method === 'PUT')?.body).toEqual({ result_label: 'public', result_untrusted: false, clearance: 'private' });
    expect(results('mappe').value).toBe('private');

    fireEvent.click(await row('mappe__world_query').findByTitle('Togli la classificazione (torna il più stretto)'));
    await waitFor(() => expect(screen.queryByLabelText('Etichetta dei risultati di mappe__world_query')).toBeNull());
    expect(notify).toHaveBeenLastCalledWith('success', "'mappe__world_query' torna alla regola del suo server.");
  });

  it('mostra le regole di singoli strumenti già salvate, sotto il loro server', async () => {
    setup([rule('mappe', 'private', 'private'), rule('mappe__trip_plan', 'internal', 'public')]);
    await waitFor(() => expect(results('mappe__trip_plan').value).toBe('internal'));
    const names = screen.getAllByText(/^(mappe|negozi)/, { selector: 'span' }).map((el) => el.textContent);
    expect(names).toEqual(['mappe', 'mappe__trip_plan', 'negozi']);
  });
});
