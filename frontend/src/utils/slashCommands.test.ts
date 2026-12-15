import { describe, expect, it, vi } from 'vitest';
import { findSlashCommand, helpText, runSlashCommand, SLASH_COMMANDS, type SlashCommand } from './slashCommands';

const ctx = () => ({ compact: vi.fn(), say: vi.fn() });

describe('comandi con la barra', () => {
  it('i nomi sono in inglese e senza la barra: /compact è registrato, /compatta no', () => {
    expect(SLASH_COMMANDS.map((c) => c.name)).toContain('compact');
    expect(SLASH_COMMANDS.every((c) => /^[a-z][a-z-]*$/.test(c.name) && c.help.length > 0)).toBe(true);
    expect(findSlashCommand('/compact')?.name).toBe('compact');
    expect(findSlashCommand('/compatta')).toBeUndefined();
  });

  it('/compact da solo viene eseguito e intercettato', () => {
    const c = ctx();
    expect(runSlashCommand('/compact', c)).toBe(true);
    expect(c.compact).toHaveBeenCalledTimes(1);
    expect(runSlashCommand('  /Compact  ', c)).toBe(true); // spazi e maiuscole non contano
    expect(c.compact).toHaveBeenCalledTimes(2);
  });

  it.each(['/compact adesso', 'fai /compact', '/etc/hosts', '/sconosciuto', '/', '//compact', ''])('"%s" è un messaggio, non un comando', (text) => {
    const c = ctx();
    expect(runSlashCommand(text, c)).toBe(false);
    expect(c.compact).not.toHaveBeenCalled();
    expect(c.say).not.toHaveBeenCalled();
  });

  it('/help elenca i comandi registrati', () => {
    const c = ctx();
    expect(runSlashCommand('/help', c)).toBe(true);
    expect(c.say).toHaveBeenCalledWith(helpText());
    expect(helpText()).toContain('/compact');
  });

  it('il registro è estendibile: un comando nuovo segue le stesse regole', () => {
    const run = vi.fn();
    const registry: SlashCommand[] = [...SLASH_COMMANDS, { name: 'model', help: 'cambia modello', run }];
    expect(runSlashCommand('/model', ctx(), registry)).toBe(true);
    expect(run).toHaveBeenCalledTimes(1);
    expect(runSlashCommand('/model', ctx())).toBe(false); // il registro di default non lo conosce
    expect(helpText(registry)).toContain('/model cambia modello');
  });
});
