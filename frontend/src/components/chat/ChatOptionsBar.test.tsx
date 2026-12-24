import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ChatOptions } from '../../hooks/useChatOptions';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import { ChatOptionsBar } from './ChatOptionsBar';
import type { MemoryControls } from './MemorySwitches';

vi.mock('../ModelSelector', () => ({ ModelSelector: () => <div data-testid="model-selector" /> }));

afterEach(cleanup);

function fakeOptions(overrides: Partial<ChatOptions> = {}): ChatOptions {
  return {
    securityMode: 'auto',
    setSecurityMode: vi.fn(),
    delegation: 'auto',
    setDelegation: vi.fn(),
    webSearch: 'auto',
    setWebSearch: vi.fn(),
    reasoningEffort: 'auto',
    setReasoningEffort: vi.fn(),
    selection: null,
    setSelection: vi.fn(),
    ...overrides,
  } as unknown as ChatOptions;
}

const fakeMemory = (overrides: Partial<MemoryControls> = {}): MemoryControls => ({
  isolated: false,
  clean: false,
  incognito: false,
  locked: {},
  toggle: vi.fn(),
  ...overrides,
});

const models = { providers: [], refreshModels: vi.fn() } as unknown as ModelCatalog;

describe('opzioni dell\'invio', () => {
  it('con i default fuori restano solo il pulsante e il modello', () => {
    render(<ChatOptionsBar options={fakeOptions()} models={models} level="public" onLevelChange={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Opzioni' }).getAttribute('aria-expanded')).toBe('false');
    expect(screen.getByTestId('model-selector')).toBeTruthy();
    expect(screen.queryAllByTestId(/^option-change-/)).toHaveLength(0);
  });

  it('Auto è il default: Normal invece compare come chip', () => {
    render(<ChatOptionsBar options={fakeOptions({ securityMode: 'normal' })} models={models} level="public" onLevelChange={vi.fn()} />);
    expect(screen.getAllByTestId(/^option-change-/).map((c) => c.textContent)).toEqual(['Normal']);
  });

  it('le scelte diverse dal default restano visibili come chip, e una chip apre il pannello', () => {
    const options = fakeOptions({ securityMode: 'dangerous', webSearch: 'on', delegation: 'never', reasoningEffort: 'high' });
    render(<ChatOptionsBar options={options} models={models} level="internal" onLevelChange={vi.fn()} memory={fakeMemory({ incognito: true, isolated: true, clean: true })} />);
    const chips = screen.getAllByTestId(/^option-change-/).map((c) => c.textContent);
    expect(chips).toEqual(['Dangerous', 'Dati interni', 'Incognito', 'Web: sempre', 'In background: mai', 'Ragionamento: alto']);
    fireEvent.click(screen.getByTestId('option-change-security'));
    expect(screen.getByRole('dialog', { name: "Opzioni dell'invio" })).toBeTruthy();
  });

  it('il pannello cambia le opzioni e mostra la spiegazione della scelta attiva', () => {
    const options = fakeOptions();
    const onLevelChange = vi.fn();
    const memory = fakeMemory();
    render(<ChatOptionsBar options={options} models={models} level="public" onLevelChange={onLevelChange} memory={memory} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
    const dialog = screen.getByRole('dialog');
    expect(dialog.textContent).toContain('Un revisore (lo stesso modello della chat) decide le conferme: approva, rifiuta o chiede a te.');
    const security = within(screen.getByRole('group', { name: 'Sicurezza' }));
    expect(security.getByRole('button', { name: 'Auto' }).getAttribute('aria-pressed')).toBe('true');
    expect(security.getByRole('button', { name: 'Normal' }).getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(screen.getByRole('button', { name: 'Normal' }));
    expect(options.setSecurityMode).toHaveBeenCalledWith('normal');

    fireEvent.click(screen.getByRole('button', { name: 'Dangerous' }));
    expect(options.setSecurityMode).toHaveBeenCalledWith('dangerous');
    fireEvent.click(screen.getByRole('button', { name: 'Interni' }));
    expect(onLevelChange).toHaveBeenCalledWith('internal');
    fireEvent.click(within(screen.getByRole('group', { name: 'Ricerca web' })).getByRole('button', { name: 'Mai' }));
    expect(options.setWebSearch).toHaveBeenCalledWith('off');
    fireEvent.click(screen.getByRole('checkbox', { name: /Incognito/ }));
    expect(memory.toggle).toHaveBeenCalledWith('incognito', true);
    fireEvent.change(screen.getByRole('combobox', { name: 'Ragionamento' }), { target: { value: 'high' } });
    expect(options.setReasoningEffort).toHaveBeenCalledWith('high');
    fireEvent.change(screen.getByRole('combobox', { name: 'Ragionamento' }), { target: { value: 'auto' } });
    expect(options.setReasoningEffort).toHaveBeenLastCalledWith('auto');
  });

  it('"Ragionamento" offre Auto, Spento, Basso, Alto e Massimo; Auto è il default e non è una chip', () => {
    render(<ChatOptionsBar options={fakeOptions()} models={models} level="public" onLevelChange={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
    const select = screen.getByRole('combobox', { name: 'Ragionamento' }) as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => [o.value, o.textContent])).toEqual([
      ['auto', 'Auto'],
      ['off', 'Spento'],
      ['low', 'Basso'],
      ['high', 'Alto'],
      ['max', 'Massimo'],
    ]);
    expect(select.value).toBe('auto');
    expect(screen.queryByTestId('option-change-reasoning')).toBeNull();
  });

  it('ogni scelta diversa da Auto compare come chip col suo nome', () => {
    render(<ChatOptionsBar options={fakeOptions({ reasoningEffort: 'max' })} models={models} level="public" onLevelChange={vi.fn()} />);
    expect(screen.getByTestId('option-change-reasoning').textContent).toBe('Ragionamento: massimo');
  });

  it('"In background" offre Auto, Sempre e Mai, mostra la scelta attiva e la cambia', () => {
    const options = fakeOptions();
    render(<ChatOptionsBar options={options} models={models} level="public" onLevelChange={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
    const group = within(screen.getByRole('group', { name: 'In background' }));
    expect(group.getAllByRole('button').map((b) => b.textContent)).toEqual(['Auto', 'Sempre', 'Mai']);
    expect(group.getByRole('button', { name: 'Auto' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('dialog').textContent).toContain('Il modello decide: le richieste brevi restano nella chat');

    fireEvent.click(group.getByRole('button', { name: 'Sempre' }));
    expect(options.setDelegation).toHaveBeenCalledWith('always');
    fireEvent.click(group.getByRole('button', { name: 'Mai' }));
    expect(options.setDelegation).toHaveBeenLastCalledWith('never');
  });

  it('Auto è il default di "In background": Sempre compare come chip', () => {
    render(<ChatOptionsBar options={fakeOptions({ delegation: 'always' })} models={models} level="public" onLevelChange={vi.fn()} />);
    expect(screen.getAllByTestId(/^option-change-/).map((c) => c.textContent)).toEqual(['In background: sempre']);
  });

  it('Esc chiude il pannello e riporta il focus sul pulsante; un clic fuori lo chiude', () => {
    render(<ChatOptionsBar options={fakeOptions()} models={models} level="public" onLevelChange={vi.fn()} />);
    const button = screen.getByRole('button', { name: 'Opzioni' });
    fireEvent.click(button);
    expect(document.activeElement?.textContent).toBe('Safest');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(button);

    fireEvent.click(button);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('senza livello della conversazione il pannello non lo offre', () => {
    render(<ChatOptionsBar options={fakeOptions()} models={models} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
    expect(screen.queryByRole('group', { name: 'Dati della conversazione' })).toBeNull();
    expect(screen.getByRole('group', { name: 'Sicurezza' })).toBeTruthy();
  });
});
