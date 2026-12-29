import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { resetUiSurfaces, type UiBlock, type UiSurface } from '../../api/ui';
import { jsonResponse, mockBackend } from '../../test/backend';
import { MessageUiBlocks } from './MessageUiBlocks';

const CHARS = { title: 24, heading: 24, label: 24, value: 8, unit: 6, note: 32, text: 90, item_label: 24, item_value: 10, question: 40, option: 16, x: 8, alt: 80, spoken: 240 };
const watch: UiSurface = {
  name: 'watch', types: ['number', 'text', 'progress', 'list', 'chart', 'choice'], components: 3, list_items: 4, choices: 3,
  grid_items: 0, points: 24, chart_kinds: ['line'], text_lines: 3, chars: CHARS,
};

const rows = Array.from({ length: 7 }, (_, i) => ({ label: `Voce ${i + 1}`, value: `${i}` }));
const BLOCK: UiBlock = {
  id: 'ui_1',
  version: 1,
  surface: 'web',
  title: 'Casa',
  spoken: 'Oggi 3,2 kWh.',
  components: [
    { type: 'number', value: '3,2', unit: 'kWh', label: 'Consumo', tone: 'warning' },
    { type: 'list', items: rows },
    { type: 'choice', question: 'Che cosa faccio?', options: [{ id: 'si', label: 'Spegni' }, { id: 'no', label: 'Lascia' }] },
  ],
};

const backend = () => mockBackend({ 'GET /v1/ui/surfaces': () => jsonResponse({ watch, panel: { ...watch, name: 'panel', list_items: 12, components: 8 } }) });

beforeEach(() => {
  resetUiSurfaces();
  backend();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('MessageUiBlocks', () => {
  it('disegna i componenti, con `spoken` come descrizione del blocco', () => {
    render(<MessageUiBlocks blocks={[BLOCK]} />);
    const region = screen.getByRole('region', { name: 'Oggi 3,2 kWh.' });
    expect(within(region).getByText('Casa')).toBeTruthy();
    expect(within(region).getByText('Consumo')).toBeTruthy();
    expect(within(region).getByText('Voce 7')).toBeTruthy();
    expect(within(region).getByRole('button', { name: 'Spegni' })).toHaveProperty('type', 'button');
  });

  it('il testo resta testo: niente Markdown né HTML', () => {
    render(<MessageUiBlocks blocks={[{ ...BLOCK, components: [{ type: 'text', text: '**forte** <img src=x onerror=1>' }] }]} />);
    expect(screen.getByText('**forte** <img src=x onerror=1>')).toBeTruthy();
    expect(document.querySelector('img, strong')).toBeNull();
  });

  it('di una versione o un tipo sconosciuto mostra solo `spoken`', () => {
    render(<MessageUiBlocks blocks={[{ ...BLOCK, version: 2 }, { ...BLOCK, id: 'ui_2', spoken: 'Altro.', components: [{ type: 'video' } as any] }]} />);
    expect(screen.getByText('Oggi 3,2 kWh.')).toBeTruthy();
    expect(screen.getByText('Altro.')).toBeTruthy();
    expect(screen.queryByText('Consumo')).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('senza chi sceglie i pulsanti sono spenti', () => {
    render(<MessageUiBlocks blocks={[BLOCK]} />);
    expect(screen.getByRole('button', { name: 'Spegni' })).toHaveProperty('disabled', true);
  });

  it('un tocco manda il blocco e l’opzione; fatta la scelta resta segnata e non se ne fa un’altra', () => {
    const onChoose = vi.fn();
    const { rerender } = render(<MessageUiBlocks blocks={[BLOCK]} chosen={new Map()} onChoose={onChoose} />);
    fireEvent.click(screen.getByRole('button', { name: 'Spegni' }));
    expect(onChoose).toHaveBeenCalledWith('ui_1', { id: 'si', label: 'Spegni' });

    rerender(<MessageUiBlocks blocks={[BLOCK]} chosen={new Map([['ui_1', 'si']])} onChoose={onChoose} />);
    const picked = screen.getByRole('button', { name: 'Spegni' });
    expect(picked.getAttribute('aria-pressed')).toBe('true');
    expect(picked).toHaveProperty('disabled', true);
    expect(screen.getByRole('button', { name: 'Lascia' })).toHaveProperty('disabled', true);
  });

  it('«Mostra come»: chiede i limiti al server solo allora, dice se quel formato non lo accetterebbe e non si sceglie', async () => {
    const { requests } = backend();
    render(<MessageUiBlocks blocks={[BLOCK]} onChoose={vi.fn()} />);
    expect(requests).toHaveLength(0);
    const open = screen.getByRole('button', { name: 'Mostra come su un altro schermo' });
    expect(screen.queryByRole('combobox')).toBeNull();
    fireEvent.click(open);
    const view = screen.getByLabelText('Mostra come');

    fireEvent.change(view, { target: { value: 'watch' } });
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Troppo per un orologio: 7 voci su 4.'));
    expect(document.querySelector('[data-view="watch"]')!.className).toContain('rounded-full');
    expect(screen.getByRole('button', { name: 'Spegni' })).toHaveProperty('disabled', true);

    fireEvent.change(view, { target: { value: 'panel' } });
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Rispetta i limiti di un pannello.'));
    expect(document.querySelector('[data-view="panel"]')!.className).toContain('aspect-video');
    expect(requests.filter((r) => r.path === '/v1/ui/surfaces')).toHaveLength(1);
  });

  it('un’immagine si scarica con le credenziali della pagina, dal suo artefatto', async () => {
    const { requests } = mockBackend({}, [[/\/download$/, () => new Response(new Blob(['x'], { type: 'image/png' }))]]);
    URL.createObjectURL = vi.fn(() => 'blob:img');
    URL.revokeObjectURL = vi.fn();
    render(<MessageUiBlocks blocks={[{ ...BLOCK, components: [{ type: 'image', artifact_id: 'art_1', alt: 'Schema' }] }]} />);
    await waitFor(() => expect(screen.getByRole('img', { name: 'Schema' }).getAttribute('src')).toBe('blob:img'));
    expect(requests[0].path).toBe('/v1/automations/artifacts/art_1/download');
  });
});
