import { describe, expect, it, vi } from 'vitest';
import { findSlashCommand, helpText, runSlashCommand, SLASH_COMMANDS, type SlashCommand } from './slashCommands';

const ctx = () => ({ compact: vi.fn(), say: vi.fn(), note: vi.fn().mockResolvedValue(true), newChat: vi.fn() });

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

  it('/note prende il resto della riga, anche su più righe', async () => {
    const c = ctx();
    await expect(runSlashCommand('/note   comprare le viti ', c)).resolves.toBe(true);
    expect(c.note).toHaveBeenLastCalledWith('comprare le viti');
    await runSlashCommand('/NOTE\nprima riga\n/etc/hosts', c);
    expect(c.note).toHaveBeenLastCalledWith('prima riga\n/etc/hosts');
    await runSlashCommand('/note', c);
    expect(c.note).toHaveBeenLastCalledWith('');
  });

  it('/note dice se il testo va tenuto: non riuscito o eccezione = false', async () => {
    const c = ctx();
    c.note.mockResolvedValueOnce(false);
    await expect(runSlashCommand('/note x', c)).resolves.toBe(false);
    vi.spyOn(console, 'error').mockImplementation(() => {});
    c.note.mockRejectedValueOnce(new Error('giù'));
    await expect(runSlashCommand('/note x', c)).resolves.toBe(false);
  });

  it.each(['/notex', '/note/viti', '/notes comprare', '/etc/note viti', 'scrivi /note viti'])('"%s" è un messaggio', (text) => {
    const c = ctx();
    expect(runSlashCommand(text, c)).toBe(false);
    expect(c.note).not.toHaveBeenCalled();
  });

  it('/help elenca anche /note con il suo argomento', () => {
    expect(helpText()).toContain('/note <testo> salva');
  });

  it.each(['/new', '/clear', ' /Clear '])('"%s" apre una nuova conversazione e non va al modello', (text) => {
    const c = ctx();
    expect(runSlashCommand(text, c)).toBe(true);
    expect(c.newChat).toHaveBeenCalledTimes(1);
    expect(c.compact).not.toHaveBeenCalled();
  });

  it.each(['/new chat sul meteo', '/clear tutto'])('"%s" ha del testo dopo: è un messaggio', (text) => {
    const c = ctx();
    expect(runSlashCommand(text, c)).toBe(false);
    expect(c.newChat).not.toHaveBeenCalled();
  });

  it('/help elenca anche /new e /clear', () => {
    expect(helpText()).toContain('/new ');
    expect(helpText()).toContain('/clear ');
  });
});
