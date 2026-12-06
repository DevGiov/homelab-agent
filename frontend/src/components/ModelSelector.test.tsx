import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CatalogProvider } from '../api/providers';
import { MAX_EVENT_ERRORS } from '../hooks/modelEvents';
import { jsonResponse, mockBackend } from '../test/backend';
import { ModelSelector } from './ModelSelector';

/** EventSource finto: registra gli URL aperti e lascia al test mandare messaggi ed errori. */
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onmessage: ((e: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }
  close() {
    this.closed = true;
  }
  emit(data: object) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

const LOCAL: CatalogProvider = {
  name: 'llamacpp',
  display_name: 'llama-swap',
  kind: 'openai_compat',
  cloud: false,
  clearance: 'private',
  healthy: true,
  models: [
    { id: 'Qwen3.6-35B', is_vision: true, input_modalities: ['text', 'image'], is_loaded: true },
    { id: 'Gemma-4-26B', is_vision: false, input_modalities: ['text'], is_loaded: false },
  ],
};

const CLOUD: CatalogProvider = {
  name: 'bedrock',
  display_name: 'AWS Bedrock',
  kind: 'bedrock',
  cloud: true,
  clearance: 'internal',
  healthy: false,
  models: [{ id: 'claude-sonnet', is_vision: true, input_modalities: ['text'] }],
};

beforeEach(() => {
  localStorage.clear();
  FakeEventSource.instances = [];
  vi.stubGlobal('EventSource', FakeEventSource);
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function open(props: Partial<React.ComponentProps<typeof ModelSelector>> = {}) {
  const onSelect = vi.fn();
  const utils = render(<ModelSelector selected={{ provider: 'llamacpp', model: 'Qwen3.6-35B' }} onSelect={onSelect} providers={[LOCAL, CLOUD]} {...props} />);
  fireEvent.click(screen.getByRole('button', { name: /Qwen3.6-35B|claude-sonnet/ }));
  return { onSelect, ...utils };
}

describe('ModelSelector: gruppi per provider', () => {
  it('raggruppa i modelli sotto il nome visibile del provider, con locale o cloud e il livello', () => {
    open();
    const local = screen.getByRole('group', { name: 'llama-swap' });
    expect(within(local).getByText('locale')).toBeTruthy();
    expect(within(local).getByText('riceve dati privati')).toBeTruthy();
    expect(within(local).getByText('Gemma-4-26B')).toBeTruthy();
    expect(within(local).queryByText('claude-sonnet')).toBeNull();

    const cloud = screen.getByRole('group', { name: 'AWS Bedrock' });
    expect(within(cloud).getByText('cloud')).toBeTruthy();
    expect(within(cloud).getByText('riceve dati interni')).toBeTruthy();
    expect(within(cloud).getByText('claude-sonnet')).toBeTruthy();
  });

  it('un provider non raggiungibile resta nell\'elenco, segnato', () => {
    open();
    expect(within(screen.getByRole('group', { name: 'AWS Bedrock' })).getByText('non raggiungibile')).toBeTruthy();
    expect(within(screen.getByRole('group', { name: 'llama-swap' })).queryByText('non raggiungibile')).toBeNull();
  });

  it('tiene i dettagli di oggi: visione e modello caricato', () => {
    open();
    const local = screen.getByRole('group', { name: 'llama-swap' });
    expect(within(local).getByText('Visione')).toBeTruthy();
    expect(within(local).getByText('In VRAM')).toBeTruthy();
  });

  it('un modello cloud non è mai "In VRAM", anche se il server lo desse caricato', () => {
    open({ providers: [LOCAL, { ...CLOUD, models: [{ ...CLOUD.models[0], is_loaded: true }] }] });
    expect(within(screen.getByRole('group', { name: 'AWS Bedrock' })).queryByText('In VRAM')).toBeNull();
    expect(within(screen.getByRole('group', { name: 'llama-swap' })).getByText('In VRAM')).toBeTruthy();
  });

  it('scegliere un modello dà la coppia (provider, modello)', () => {
    const { onSelect } = open();
    fireEvent.click(within(screen.getByRole('group', { name: 'AWS Bedrock' })).getByText('claude-sonnet'));
    expect(onSelect).toHaveBeenCalledWith({ provider: 'bedrock', model: 'claude-sonnet' });
  });

  it('la ricerca filtra tra i provider e toglie i gruppi vuoti', () => {
    open();
    fireEvent.change(screen.getByPlaceholderText('Cerca modello...'), { target: { value: 'claude' } });
    expect(screen.queryByRole('group', { name: 'llama-swap' })).toBeNull();
    expect(screen.getByRole('group', { name: 'AWS Bedrock' })).toBeTruthy();
  });
});

describe('ModelSelector: caricamento su llama.cpp', () => {
  const choose = (name: string) => fireEvent.click(screen.getByText(name));
  const confirmLoad = (name: string) => fireEvent.click(screen.getByRole('button', { name: `Carica «${name}»` }));

  it('un modello locale non caricato si carica sul suo provider, dopo la conferma', async () => {
    const { requests } = mockBackend({ 'POST /v1/providers/llamacpp/models/load': () => jsonResponse({ status: 'ok' }) });
    const onRefresh = vi.fn();
    const { onSelect } = open({ onRefreshModels: onRefresh });
    choose('Gemma-4-26B');
    confirmLoad('Gemma-4-26B');
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith({ provider: 'llamacpp', model: 'Gemma-4-26B' }));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(requests.find((r) => r.path === '/v1/providers/llamacpp/models/load')?.body).toEqual({ model: 'Gemma-4-26B' });
  });

  it('con un altro modello in memoria chiede conferma, coi testi del contratto', () => {
    mockBackend({});
    open();
    choose('Gemma-4-26B');
    const dialog = screen.getByRole('alertdialog');
    expect(within(dialog).getByText('Caricare un altro modello?')).toBeTruthy();
    expect(dialog.textContent).toContain(
      '«Qwen3.6-35B» è ora in memoria sulla GPU. Caricare «Gemma-4-26B» lo scarica: risposte o lavori in corso con quel modello potrebbero interrompersi, e il caricamento richiede da alcuni secondi a qualche minuto.',
    );
    expect(within(dialog).getByRole('button', { name: 'Carica «Gemma-4-26B»' })).toBeTruthy();
    expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Annulla' }));
  });

  it('«Annulla» non sceglie e non carica nulla', async () => {
    const { requests } = mockBackend({});
    const { onSelect } = open();
    choose('Gemma-4-26B');
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(onSelect).not.toHaveBeenCalled();
    expect(requests.filter((r) => r.path.endsWith('/models/load'))).toHaveLength(0);
  });

  it('non chiede conferma se nessun altro modello del provider è in memoria', async () => {
    const idle = { ...LOCAL, models: LOCAL.models.map((m) => ({ ...m, is_loaded: false })) };
    mockBackend({ 'POST /v1/providers/llamacpp/models/load': () => jsonResponse({ status: 'ok' }) });
    const { onSelect } = open({ providers: [idle, CLOUD] });
    choose('Gemma-4-26B');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith({ provider: 'llamacpp', model: 'Gemma-4-26B' }));
  });

  it('non chiede conferma per un modello già in caricamento', () => {
    mockBackend({});
    const loading = { ...LOCAL, models: [LOCAL.models[0], { ...LOCAL.models[1], is_loading: true }] };
    const { onSelect } = open({ providers: [loading, CLOUD] });
    choose('Gemma-4-26B');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onSelect).toHaveBeenCalledWith({ provider: 'llamacpp', model: 'Gemma-4-26B' });
  });

  it('non chiede conferma per un modello cloud', async () => {
    const { requests } = mockBackend({});
    const { onSelect } = open();
    choose('claude-sonnet');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onSelect).toHaveBeenLastCalledWith({ provider: 'bedrock', model: 'claude-sonnet' });
    await Promise.resolve();
    expect(requests.filter((r) => r.path.endsWith('/models/load'))).toHaveLength(0);
  });

  it('non chiede conferma per un modello cloud, anche se il server dicesse caricato un altro', () => {
    mockBackend({});
    const twoModels = { ...CLOUD, models: [{ ...CLOUD.models[0], is_loaded: true }, { id: 'claude-haiku', is_vision: false, input_modalities: ['text'] }] };
    const { onSelect } = open({ providers: [LOCAL, twoModels] });
    choose('claude-haiku');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onSelect).toHaveBeenCalledWith({ provider: 'bedrock', model: 'claude-haiku' });
  });

  it('non chiede conferma per un motore locale senza caricamento in VRAM (Ollama)', () => {
    mockBackend({});
    const ollama: CatalogProvider = { ...LOCAL, name: 'ollama', display_name: 'Ollama', kind: 'ollama' };
    const { onSelect } = open({ providers: [LOCAL, ollama] });
    fireEvent.click(within(screen.getByRole('group', { name: 'Ollama' })).getByText('Gemma-4-26B'));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onSelect).toHaveBeenCalledWith({ provider: 'ollama', model: 'Gemma-4-26B' });
  });

  it('non chiede conferma per il modello già caricato', async () => {
    const { requests } = mockBackend({});
    const { onSelect } = open({ selected: { provider: 'bedrock', model: 'claude-sonnet' } });
    fireEvent.click(within(screen.getByRole('group', { name: 'llama-swap' })).getByText('Qwen3.6-35B'));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(onSelect).toHaveBeenLastCalledWith({ provider: 'llamacpp', model: 'Qwen3.6-35B' });
    await Promise.resolve();
    expect(requests.filter((r) => r.path.endsWith('/models/load'))).toHaveLength(0);
  });

  it('un caricamento fallito si vede e la scelta torna alla precedente', async () => {
    mockBackend({ 'POST /v1/providers/llamacpp/models/load': () => jsonResponse({ detail: 'VRAM insufficiente' }, 500) });
    const { onSelect } = open();
    choose('Gemma-4-26B');
    confirmLoad('Gemma-4-26B');
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Caricamento di «Gemma-4-26B» non riuscito');
    expect(alert.textContent).toContain('VRAM insufficiente');
    expect(onSelect).toHaveBeenNthCalledWith(1, { provider: 'llamacpp', model: 'Gemma-4-26B' });
    expect(onSelect).toHaveBeenNthCalledWith(2, { provider: 'llamacpp', model: 'Qwen3.6-35B' });
  });

  it('un modello cloud non chiede nessun caricamento', async () => {
    const { requests } = mockBackend({});
    const { onSelect } = open();
    fireEvent.click(screen.getByText('claude-sonnet'));
    expect(onSelect).toHaveBeenCalled();
    await Promise.resolve();
    expect(requests.filter((r) => r.path.endsWith('/models/load'))).toHaveLength(0);
  });
});

describe('ModelSelector: eventi di caricamento', () => {
  it('un solo EventSource per l\'app, con l\'URL da apiUrl e il provider llama.cpp', () => {
    render(
      <>
        <ModelSelector selected={null} onSelect={vi.fn()} providers={[CLOUD, LOCAL]} />
        <ModelSelector selected={null} onSelect={vi.fn()} providers={[CLOUD, LOCAL]} />
      </>,
    );
    expect(FakeEventSource.instances.map((i) => i.url)).toEqual(['/v1/models/events?provider=llamacpp']);
  });

  it('senza un provider llama.cpp non apre nessun canale', () => {
    render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[CLOUD]} />);
    expect(FakeEventSource.instances).toHaveLength(0);
  });

  it('chiude il canale quando l\'ultimo selettore sparisce', () => {
    const { unmount } = render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[LOCAL]} />);
    unmount();
    expect(FakeEventSource.instances[0].closed).toBe(true);
  });

  it('un evento "loading" segna il modello di quel provider e rilegge il catalogo', () => {
    const onRefresh = vi.fn();
    render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[LOCAL]} onRefreshModels={onRefresh} />);
    fireEvent.click(screen.getByRole('button'));
    act(() => FakeEventSource.instances[0].emit({ model: 'Gemma-4-26B', status: 'loading' }));
    expect(within(screen.getByRole('group', { name: 'llama-swap' })).getByText('Caricamento...')).toBeTruthy();
    expect(onRefresh).toHaveBeenCalled();
    act(() => FakeEventSource.instances[0].emit({ model: 'Gemma-4-26B', status: 'ready' }));
    expect(screen.queryByText('Caricamento...')).toBeNull();
  });

  it('dopo troppi errori chiude il canale, e mentre un modello si carica rilegge il catalogo a intervalli', () => {
    vi.useFakeTimers();
    const onRefresh = vi.fn();
    const loading = { ...LOCAL, models: [LOCAL.models[0], { ...LOCAL.models[1], is_loading: true }] };
    render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[loading]} onRefreshModels={onRefresh} />);
    // Con il canale vivo non serve il polling
    act(() => vi.advanceTimersByTime(20_000));
    expect(onRefresh).not.toHaveBeenCalled();

    const source = FakeEventSource.instances[0];
    act(() => {
      for (let i = 0; i < MAX_EVENT_ERRORS; i++) source.onerror?.();
    });
    expect(source.closed).toBe(true);
    act(() => vi.advanceTimersByTime(8000));
    expect(onRefresh.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('senza modelli in caricamento il polling non parte, nemmeno a canale chiuso', () => {
    vi.useFakeTimers();
    const onRefresh = vi.fn();
    render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[LOCAL]} onRefreshModels={onRefresh} />);
    act(() => {
      for (let i = 0; i < MAX_EVENT_ERRORS; i++) FakeEventSource.instances[0].onerror?.();
    });
    act(() => vi.advanceTimersByTime(20_000));
    expect(onRefresh).not.toHaveBeenCalled();
  });
});

describe('ModelSelector: preferiti per (provider, modello)', () => {
  const twin = (provider: string, display: string): CatalogProvider => ({
    ...LOCAL,
    name: provider,
    display_name: display,
    models: [{ id: 'Stesso-Nome', is_vision: false, input_modalities: ['text'] }],
  });

  it('lo stesso nome su due provider sono due modelli: il preferito è uno solo', () => {
    render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[twin('uno', 'Uno'), twin('due', 'Due')]} />);
    fireEvent.click(screen.getByRole('button'));
    fireEvent.click(within(screen.getByRole('group', { name: 'Due' })).getByRole('button', { name: /Aggiungi ai preferiti/ }));
    expect(JSON.parse(localStorage.getItem('homelab_favorite_models')!)).toEqual([JSON.stringify(['due', 'Stesso-Nome'])]);
    // Il preferito sale in cima con il nome del suo provider; l'altro resta nel suo gruppo
    expect(screen.getByText('Preferiti')).toBeTruthy();
    expect(within(screen.getByRole('group', { name: 'Uno' })).getByText('Stesso-Nome')).toBeTruthy();
    expect(screen.queryByRole('group', { name: 'Due' })).toBeNull();
  });

  it('i preferiti salvati col solo nome (formato vecchio) si scartano', () => {
    localStorage.setItem('homelab_favorite_models', JSON.stringify(['Gemma-4-26B']));
    open();
    expect(screen.queryByText('Preferiti')).toBeNull();
  });
});

describe('ModelSelector: menu', () => {
  it('si ancora a destra, largo al più 28rem o la pagina meno 1,5rem, alto in dvh: sta a 390 px', () => {
    open();
    const menu = screen.getByTestId('model-menu');
    expect(menu.className).toContain('right-0');
    expect(menu.className).not.toMatch(/(^|\s)left-0/);
    expect(menu.className).toContain('w-[min(28rem,calc(100vw_-_1.5rem))]');
    expect(menu.className).toMatch(/max-h-\[min\(24rem,70dvh\)\]/);
    // Niente larghezza fissa che esce dallo schermo
    expect(menu.className).not.toMatch(/(^|\s)(w-80|sm:w-\[28rem\])/);
  });

  it('con align="left" si ancora a sinistra', () => {
    open({ align: 'left' });
    expect(screen.getByTestId('model-menu').className).toContain('left-0');
  });

  it('sotto sm il nome va su due righe e i badge sotto; da sm una riga sola', () => {
    open();
    const option = screen.getByRole('option', { name: /Qwen3\.6-35B/ });
    expect(option.className).toContain('flex-col');
    expect(option.className).toContain('sm:flex-row');
    const name = within(option).getByText('Qwen3.6-35B');
    expect(name.className).toContain('line-clamp-2');
    expect(name.className).toContain('sm:truncate');
  });
});

describe('ModelSelector: tastiera', () => {
  it('le voci sono opzioni di un listbox, con la scelta corrente segnata', () => {
    open();
    expect(screen.getByRole('listbox', { name: 'Modelli' })).toBeTruthy();
    const options = screen.getAllByRole('option');
    expect(options.map((o) => o.getAttribute('aria-selected'))).toEqual(['true', 'false', 'false']);
  });

  it('Freccia giù dalla ricerca porta alle voci, Invio sceglie', () => {
    const { onSelect } = open();
    mockBackend({});
    fireEvent.keyDown(screen.getByPlaceholderText('Cerca modello...'), { key: 'ArrowDown' });
    const [first, second] = screen.getAllByRole('option');
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(second);
    fireEvent.keyDown(second, { key: 'ArrowUp' });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(screen.getByRole('option', { name: /claude-sonnet/ }), { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledWith({ provider: 'bedrock', model: 'claude-sonnet' });
  });

  it('Esc chiude il menu e riporta il focus sul pulsante', () => {
    open();
    fireEvent.keyDown(screen.getByRole('option', { name: /Qwen3\.6-35B/ }), { key: 'Escape' });
    expect(screen.queryByTestId('model-menu')).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /Qwen3.6-35B/ }));
  });
});

describe('ModelSelector: provider che non c\'è più', () => {
  it('la scelta resta visibile e segnata non disponibile, senza cambiare da sola', () => {
    const onSelect = vi.fn();
    render(<ModelSelector selected={{ provider: 'vecchio', model: 'm1' }} onSelect={onSelect} providers={[LOCAL]} />);
    const trigger = screen.getByRole('button', { name: /m1/ });
    expect(trigger.textContent).toContain('vecchio · m1');
    expect(trigger.textContent).toContain('non disponibile');
    expect(onSelect).not.toHaveBeenCalled();

    fireEvent.click(trigger);
    expect(screen.getByRole('alert').textContent).toContain('vecchio · m1');
    expect(screen.getByRole('alert').textContent).toContain('non è disponibile');
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('senza una scelta mostra il modello predefinito', () => {
    render(<ModelSelector selected={null} onSelect={vi.fn()} providers={[LOCAL]} />);
    expect(screen.getByRole('button').textContent).toContain('Modello: predefinito');
  });
});
