// Comandi con la barra scritti nel campo del messaggio (W23). I nomi sono in inglese, adesso e in futuro: `/compact`.
// Un comando si intercetta solo se è scritto da solo e il nome è registrato: ogni altro testo che inizia con `/` (un
// percorso, `/etc/hosts`) è un messaggio come gli altri. Per aggiungere un comando basta una voce in `SLASH_COMMANDS`.

/** Quello che un comando può fare: l'host (la chat) lo fornisce. */
export interface SlashContext {
  /** "Compatta ora" sulla conversazione aperta. */
  compact: () => Promise<void> | void;
  /** Mostra un testo all'utente (un avviso, l'aiuto). */
  say: (text: string) => void;
}

export interface SlashCommand {
  /** Il nome senza la barra, minuscolo, in inglese. */
  name: string;
  /** Una riga che dice cosa fa, in italiano (la mostra `/help`). */
  help: string;
  run: (ctx: SlashContext) => Promise<void> | void;
}

export const SLASH_COMMANDS: SlashCommand[] = [
  {
    name: 'compact',
    help: 'riassume ora i messaggi vecchi della conversazione, come "Compatta ora"',
    run: (ctx) => ctx.compact(),
  },
  {
    name: 'help',
    help: 'elenca i comandi',
    run: (ctx) => ctx.say(helpText()),
  },
];

/** Il testo di `/help`. */
export function helpText(commands: SlashCommand[] = SLASH_COMMANDS): string {
  return `Comandi: ${commands.map((c) => `/${c.name} ${c.help}`).join('; ')}.`;
}

const ALONE = /^\/([a-z][a-z-]*)$/i;

/** Il comando registrato che `text` scrive da solo, altrimenti undefined (il testo è un messaggio). */
export function findSlashCommand(text: string, commands: SlashCommand[] = SLASH_COMMANDS): SlashCommand | undefined {
  const match = ALONE.exec(text.trim());
  return match ? commands.find((c) => c.name === match[1].toLowerCase()) : undefined;
}

/** Esegue `text` se è un comando registrato scritto da solo; dice se l'ha intercettato (allora non va mandato al modello). */
export function runSlashCommand(text: string, ctx: SlashContext, commands: SlashCommand[] = SLASH_COMMANDS): boolean {
  const command = findSlashCommand(text, commands);
  if (!command) return false;
  Promise.resolve(command.run(ctx)).catch((err) => console.error(`Comando /${command.name} non riuscito:`, err));
  return true;
}
