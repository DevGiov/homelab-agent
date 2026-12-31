import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Le schede caricano i propri dati: qui conta la barra delle schede, non il loro contenuto
vi.mock('./GeneralTab', () => ({ GeneralTab: () => <div>contenuto generale</div> }));
vi.mock('./providers/ProvidersTab', () => ({ ProvidersTab: () => <div>contenuto provider</div> }));
vi.mock('./AppearanceTab', () => ({ AppearanceTab: () => <div>contenuto aspetto</div> }));
vi.mock('./SecurityTab', () => ({ SecurityTab: () => <div>contenuto sicurezza</div> }));
vi.mock('./access/AccessTab', () => ({ AccessTab: () => <div>contenuto accesso</div> }));
vi.mock('./mcp/McpTab', () => ({ McpTab: () => <div>contenuto mcp</div> }));
vi.mock('./channels/ChannelsTab', () => ({ ChannelsTab: () => <div>contenuto canali</div> }));
vi.mock('./home/HomeTab', () => ({ HomeTab: () => <div>contenuto casa</div> }));
vi.mock('./devices/DevicesTab', () => ({ DevicesTab: () => <div>contenuto dispositivi</div> }));
vi.mock('./tasks/TaskTab', () => ({ TaskTab: () => <div>contenuto task</div> }));
vi.mock('./memory/MemoryTab', () => ({ MemoryTab: () => <div>contenuto memoria</div> }));
vi.mock('./search/SearchTab', () => ({ SearchTab: () => <div>contenuto ricerca</div> }));
vi.mock('./voice/VoiceTab', () => ({ VoiceTab: () => <div>contenuto voce</div> }));
vi.mock('./agent/AgentTab', () => ({ AgentTab: () => <div>contenuto agente</div> }));

import { SettingsModal } from './SettingsModal';

vi.mock('./assistant/AssistantTab', () => ({ AssistantTab: () => <div>contenuto assistente</div> }));

afterEach(cleanup);

const NAMES = ['Assistente', 'Generale', 'Provider', 'Aspetto', 'Sicurezza', 'Accesso', 'Server MCP', 'Canali', 'Casa e servizi', 'Dispositivi', 'Ascolto e sensori', 'Task', 'Memoria', 'Ricerca web', 'Agente', 'Voce e modelli'];

describe('schede delle impostazioni', () => {
  it('sono una tablist con nome; la scheda attiva è selezionata e collegata al pannello', () => {
    render(<SettingsModal onClose={() => {}} />);
    const list = screen.getByRole('tablist', { name: 'Sezioni delle impostazioni' });
    const tabs = screen.getAllByRole('tab');
    expect(tabs.map((t) => t.textContent)).toEqual(NAMES);
    expect(list.contains(tabs[0])).toBe(true);
    expect(tabs.map((t) => t.getAttribute('aria-selected'))).toEqual(NAMES.map((_, i) => String(i === 1)));
    expect(tabs.map((t) => t.tabIndex)).toEqual(NAMES.map((_, i) => (i === 1 ? 0 : -1)));

    const panel = screen.getByRole('tabpanel');
    expect(panel.getAttribute('aria-labelledby')).toBe(tabs[1].id);
    for (const t of tabs) expect(t.getAttribute('aria-controls')).toBe(panel.id);
    expect(new Set(tabs.map((t) => t.id)).size).toBe(tabs.length);
    expect(screen.getByText('contenuto generale')).toBeTruthy();
  });

  it('un clic cambia scheda e il pannello segue', () => {
    render(<SettingsModal onClose={() => {}} />);
    fireEvent.click(screen.getByRole('tab', { name: 'Sicurezza' }));
    expect(screen.getByRole('tab', { name: 'Sicurezza' }).getAttribute('aria-selected')).toBe('true');
    expect(screen.getByRole('tabpanel').getAttribute('aria-labelledby')).toBe(screen.getByRole('tab', { name: 'Sicurezza' }).id);
    expect(screen.getByText('contenuto sicurezza')).toBeTruthy();
    expect(screen.queryByText('contenuto generale')).toBeNull();
  });

  it('la scheda Accesso mostra il suo contenuto', () => {
    render(<SettingsModal onClose={() => {}} />);
    fireEvent.click(screen.getByRole('tab', { name: 'Accesso' }));
    expect(screen.getByText('contenuto accesso')).toBeTruthy();
  });

  it('la scheda Canali mostra il suo contenuto', () => {
    render(<SettingsModal onClose={() => {}} />);
    fireEvent.click(screen.getByRole('tab', { name: 'Canali' }));
    expect(screen.getByText('contenuto canali')).toBeTruthy();
    expect(screen.getByRole('tabpanel').getAttribute('aria-labelledby')).toBe(screen.getByRole('tab', { name: 'Canali' }).id);
  });

  it('frecce, Home e Fine spostano focus e scheda, con ritorno al capo opposto', () => {
    render(<SettingsModal onClose={() => {}} />);
    const tab = (name: string) => screen.getByRole('tab', { name });
    const press = (key: string) => fireEvent.keyDown(document.activeElement as HTMLElement, { key });
    tab('Generale').focus();

    press('ArrowRight');
    expect(document.activeElement).toBe(tab('Provider'));
    expect(tab('Provider').getAttribute('aria-selected')).toBe('true');
    expect(tab('Provider').tabIndex).toBe(0);
    expect(tab('Generale').tabIndex).toBe(-1);
    expect(screen.getByText('contenuto provider')).toBeTruthy();

    press('End');
    expect(document.activeElement).toBe(tab('Voce e modelli'));
    expect(screen.getByText('contenuto voce')).toBeTruthy();

    press('ArrowRight');
    expect(document.activeElement).toBe(tab('Assistente'));
    expect(screen.getByText('contenuto assistente')).toBeTruthy();

    press('ArrowLeft');
    expect(document.activeElement).toBe(tab('Voce e modelli'));

    press('Home');
    expect(document.activeElement).toBe(tab('Assistente'));
    expect(tab('Assistente').getAttribute('aria-selected')).toBe('true');
  });

  it('da sm è una griglia a righe da 4: nessuna scheda fuori dalla cornice', () => {
    render(<SettingsModal onClose={() => {}} />);
    const cls = screen.getByRole('tablist').className.split(/\s+/);
    expect(cls).toEqual(expect.arrayContaining(['sm:grid', 'grid-cols-4']));
    for (const t of screen.getAllByRole('tab')) {
      expect(t.className.split(/\s+/)).toContain('min-w-0');
    }
  });
});


describe('chiusura delle impostazioni', () => {
  it('avvisa i cataloghi dei modelli, perché la chat si aggiorni, e poi chiude', () => {
    const changed = vi.fn();
    window.addEventListener('homelab:model-catalog-changed', changed);
    const onClose = vi.fn();
    render(<SettingsModal onClose={onClose} />);
    fireEvent.click(screen.getByRole('button', { name: 'Chiudi' }));
    window.removeEventListener('homelab:model-catalog-changed', changed);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

// Quale dei due si vede lo decide il CSS (sm): jsdom li ha entrambi
describe('schede delle impostazioni su uno schermo stretto', () => {
  const list = () => screen.getByRole<HTMLSelectElement>('combobox', { name: 'Sezione delle impostazioni' });

  it('una riga con la scheda aperta apre l\'elenco di tutte, e la griglia si vede solo da sm', () => {
    render(<SettingsModal onClose={() => {}} initialTab="memory" />);
    expect(Array.from(list().options, (o) => o.text)).toEqual(NAMES);
    expect(list().selectedOptions[0].text).toBe('Memoria');
    expect(list().getAttribute('aria-controls')).toBe(screen.getByRole('tabpanel').id);
    expect(list().parentElement!.classList.contains('sm:hidden')).toBe(true);
    expect([...screen.getByRole('tablist').classList]).toEqual(expect.arrayContaining(['hidden', 'sm:grid']));
  });

  it('scegliere dall\'elenco apre la scheda, e le due restano d\'accordo', () => {
    render(<SettingsModal onClose={() => {}} />);
    fireEvent.change(list(), { target: { value: 'security' } });
    expect(screen.getByText('contenuto sicurezza')).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Sicurezza' }).getAttribute('aria-selected')).toBe('true');
    fireEvent.click(screen.getByRole('tab', { name: 'Canali' }));
    expect(list().value).toBe('channels');
  });
});
