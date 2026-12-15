import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MarkdownRenderer } from '../MarkdownRenderer';
import { fenceIsClosed } from '../../utils/fence';

afterEach(cleanup);

const fence = (spec: unknown, lang = 'chart') => '```' + lang + '\n' + (typeof spec === 'string' ? spec : JSON.stringify(spec)) + '\n```';

const line = { type: 'line', title: 'Spesa mensile', unit: '€', x_label: 'Mese', y_label: 'Costo', labels: ['Gen', 'Feb', 'Mar'], series: [{ name: 'Cibo', values: [10, 20, 15] }] };

describe('blocchi chart nella risposta', () => {
  it.each([
    ['line', { ...line }, (c: Element) => c.querySelectorAll('path[stroke]').length],
    ['area', { ...line, type: 'area' }, (c: Element) => c.querySelectorAll('path[fill-opacity]').length],
    ['bar', { ...line, type: 'bar' }, (c: Element) => c.querySelectorAll('svg g[fill] rect').length],
    ['pie', { type: 'pie', title: 'Quote', labels: ['A', 'B', 'C'], series: [{ name: 'q', values: [1, 2, 3] }] }, (c: Element) => c.querySelectorAll('svg path').length],
    ['scatter', { type: 'scatter', title: 'Punti', series: [{ name: 'p', values: [[1, 2], [2, 3], [3, 5], [4, 4]] }] }, (c: Element) => c.querySelectorAll('svg circle').length],
  ])('disegna un grafico %s', async (type, spec, count) => {
    const { container } = render(<MarkdownRenderer content={fence(spec)} />);
    const figure = await screen.findByRole('img', { name: /grafico/i });
    expect(figure.tagName.toLowerCase()).toBe('svg');
    expect(container.querySelector(`figure[data-chart-type="${type}"]`)).not.toBeNull();
    expect(count(container)).toBeGreaterThanOrEqual(type === 'pie' ? 3 : type === 'scatter' ? 4 : type === 'bar' ? 3 : 1);
    // Il JSON non resta in pagina come codice
    expect(container.querySelector('code')).toBeNull();
  });

  it('ha un nome accessibile con tipo, titolo e numero di punti, e usa le variabili del tema', async () => {
    const { container } = render(<MarkdownRenderer content={fence(line)} />);
    const svg = await screen.findByRole('img', { name: /Spesa mensile: grafico a linee, 1 serie, 3 punti/ });
    expect(svg.getAttribute('aria-label')).toContain('tabella "Dati"');
    const colors = [...container.querySelectorAll('[stroke],[fill]')].map((el) => el.getAttribute('stroke') ?? el.getAttribute('fill'));
    expect(colors).toContain('var(--chart-cat-1)');
    expect(container.innerHTML).not.toMatch(/#[0-9a-f]{6}/i);
  });

  it('mostra la legenda solo con più di una serie', async () => {
    const one = render(<MarkdownRenderer content={fence(line)} />);
    await screen.findByRole('img', { name: /grafico/i });
    expect(one.queryByRole('list', { name: 'Legenda' })).toBeNull();
    cleanup();
    const two = render(<MarkdownRenderer content={fence({ ...line, series: [...line.series, { name: 'Casa', values: [1, 2, 3] }] })} />);
    const legend = await two.findByRole('list', { name: 'Legenda' });
    expect(legend.textContent).toContain('Cibo');
    expect(legend.textContent).toContain('Casa');
  });

  it('il tasto "Dati" mostra gli stessi dati in una tabella e poi torna al grafico', async () => {
    render(<MarkdownRenderer content={fence(line)} />);
    await screen.findByRole('img', { name: /grafico/i });
    const toggle = screen.getByRole('button', { name: 'Dati' });
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(screen.queryByRole('img', { name: /grafico/i })).toBeNull();
    const table = screen.getByRole('group', { name: 'Dati del grafico' });
    expect(table.getAttribute('tabindex')).toBe('0');
    const cells = [...table.querySelectorAll('tr')].map((r) => [...r.children].map((c) => c.textContent));
    expect(cells).toEqual([
      ['Mese', 'Cibo (€)'],
      ['Gen', '10 €'],
      ['Feb', '20 €'],
      ['Mar', '15 €'],
    ]);
    fireEvent.click(toggle);
    expect(screen.getByRole('img', { name: /grafico/i })).toBeTruthy();
  });

  it('la tabella dello scatter e della torta ha le loro colonne', async () => {
    render(<MarkdownRenderer content={fence({ type: 'pie', labels: ['A', 'B'], series: [{ name: 'q', values: [1, 3] }], unit: '%' })} />);
    await screen.findByRole('img', { name: /grafico/i });
    fireEvent.click(screen.getByRole('button', { name: 'Dati' }));
    const rows = [...screen.getByRole('group', { name: 'Dati del grafico' }).querySelectorAll('tr')].map((r) => [...r.children].map((c) => c.textContent));
    expect(rows).toEqual([['Voce', 'q (%)', 'Quota'], ['A', '1%', '25%'], ['B', '3%', '75%']]);
  });

  it('il tooltip mostra i valori al passaggio del puntatore', async () => {
    render(<MarkdownRenderer content={fence({ ...line, series: [...line.series, { name: 'Casa', values: [1, 2, 3] }] })} />);
    const svg = await screen.findByRole('img', { name: /grafico/i });
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.pointerMove(svg, { clientX: 580, clientY: 50, pointerType: 'mouse' });
    const tip = screen.getByRole('status');
    expect(tip.textContent).toContain('Mar');
    expect(tip.textContent).toContain('15 €');
    expect(tip.textContent).toContain('3 €');
    fireEvent.pointerLeave(svg, { pointerType: 'mouse' });
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('il tooltip della torta mostra valore e quota', async () => {
    const { container } = render(<MarkdownRenderer content={fence({ type: 'pie', labels: ['A', 'B'], series: [{ name: 'q', values: [1, 3] }], unit: 'kg' })} />);
    await screen.findByRole('img', { name: /grafico/i });
    fireEvent.pointerEnter(container.querySelectorAll('svg path')[1]);
    expect(screen.getByRole('status').textContent).toContain('3 kg');
    expect(screen.getByRole('status').textContent).toContain('75%');
  });

  it('dice quando taglia i punti', async () => {
    const series = Array.from({ length: 14 }, (_, i) => ({ name: `s${i}`, values: [i, i + 1] }));
    render(<MarkdownRenderer content={fence({ type: 'line', labels: ['a', 'b'], series })} />);
    expect(await screen.findByText(/Mostrate le prime 12 serie su 14/)).toBeTruthy();
  });

  it('il testo del modello resta testo: nessun elemento nasce da titolo, nomi ed etichette', async () => {
    const evil = '<img src=x onerror=alert(1)><script>alert(1)</script>';
    const { container } = render(
      <MarkdownRenderer content={fence({ ...line, title: evil, labels: [evil, 'b', 'c'], series: [{ name: evil, values: [1, 2, 3] }, { name: 'n', values: [1, 2, 3] }] })} />,
    );
    await screen.findByRole('img', { name: /grafico/i });
    expect(container.querySelector('script, img')).toBeNull();
    expect(container.textContent).toContain('<script>');
  });
});

describe('grafico non valido o incompleto', () => {
  it('JSON non valido: il blocco di codice com\'è, con una nota', async () => {
    const { container } = render(<MarkdownRenderer content={fence('{"type": "line",')} />);
    expect(await screen.findByRole('note')).toBeTruthy();
    expect(screen.getByRole('note').textContent).toContain('Grafico non valido (JSON non valido)');
    expect(container.querySelector('code')?.textContent).toContain('"type": "line"');
    expect(screen.queryByRole('img')).toBeNull();
  });

  it('specifica che non supera la validazione: codice e nota con il motivo', async () => {
    const { container } = render(<MarkdownRenderer content={fence({ type: 'line', labels: ['a'], series: [{ values: [1, 2] }] })} />);
    expect((await screen.findByRole('note')).textContent).toContain('2 valori per 1 etichette');
    expect(container.querySelector('code')).not.toBeNull();
  });

  it('blocco non chiuso (streaming): resta il codice, senza grafico né nota', async () => {
    const open = '```chart\n' + JSON.stringify(line);
    const { container, rerender } = render(<MarkdownRenderer content={open} />);
    // Il blocco chiuso, ma non ancora l'ultimo recinto: il grafico compare solo quando il recinto arriva
    expect(container.querySelector('code')).not.toBeNull();
    expect(screen.queryByRole('img')).toBeNull();
    expect(screen.queryByRole('note')).toBeNull();
    rerender(<MarkdownRenderer content={open + '\n```'} />);
    expect(await screen.findByRole('img', { name: /grafico/i })).toBeTruthy();
  });

  it('il tasto "Dati" resta aperto mentre il resto della risposta continua ad arrivare', async () => {
    const block = fence(line);
    const { rerender } = render(<MarkdownRenderer content={block + '\n\nDopo'} />);
    await screen.findByRole('img', { name: /grafico/i });
    fireEvent.click(screen.getByRole('button', { name: 'Dati' }));
    rerender(<MarkdownRenderer content={block + '\n\nDopo il grafico c\'è altro testo'} />);
    expect(screen.getByRole('button', { name: 'Dati' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('un errore nel disegno non rompe la risposta: ripiega sul codice', async () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    // Valida per lo schema ma con un valore che fa fallire il disegno: simulato con un getter che lancia
    const mod = await import('./AnswerChart');
    vi.spyOn(mod, 'AnswerChart').mockImplementation(() => {
      throw new Error('boom');
    });
    const { container } = render(<MarkdownRenderer content={fence(line) + '\n\ntesto dopo'} />);
    expect(await screen.findByText('testo dopo')).toBeTruthy();
    expect(container.querySelector('code')).not.toBeNull();
    spy.mockRestore();
  });
});

describe('fenceIsClosed', () => {
  const closed = (content: string) => fenceIsClosed(content, 0, content.length);
  it('riconosce il recinto di chiusura', () => {
    expect(closed('```chart\n{}\n```')).toBe(true);
    expect(closed('```chart\n{}')).toBe(false);
    expect(closed('```chart')).toBe(false);
    expect(closed('````chart\n{}\n```')).toBe(false);
    expect(closed('~~~chart\n{}\n~~~')).toBe(true);
    expect(closed('```chart\n{}\n~~~')).toBe(false);
    expect(closed('> ```chart\n> {}\n> ```')).toBe(true);
  });
});
