// Comandi con la barra scritti nel campo del messaggio (W23). I nomi sono in inglese, adesso e in futuro: `/compact`.
// Un comando si intercetta solo se il nome è registrato ed è scritto da solo (o seguito dal testo che il comando
// accetta): ogni altro testo che inizia con `/` (un percorso, `/etc/hosts`) è un messaggio come gli altri. Per
// aggiungere un comando basta una voce in `SLASH_COMMANDS`.

/** Quello che un comando può fare: l'host (la chat) lo fornisce. */
export interface SlashContext {
  /** "Compatta ora" sulla conversazione aperta. */
  compact: () => Promise<void> | void;
  /** Mostra un testo all'utente (un avviso, l'aiuto). */
  say: (text: string) => void;
  /** Salva un appunto (senza testo dice come si usa). `false` = non è andata, e il testo resta nel campo. */
  note: (text: string) => Promise<boolean>;
  /** Apre una conversazione nuova, come il pulsante "Nuova conversazione": non cancella niente. */
  newChat: () => void;
}

export interface SlashCommand {
  /** Il nome senza la barra, minuscolo, in inglese. */
  name: string;
  /** Come si chiama il testo che può seguire il nome (`<testo>`); senza, il comando vale solo da solo. */
  argument?: string;
  /** Una riga che dice cosa fa, in italiano (la mostra `/help`). */
  help: string;
  /** Il campo si svuota solo se `run` riesce: con `false` il testo resta, per riprovare. */
  keepsText?: boolean;
  run: (ctx: SlashContext, args: string) => Promise<void | boolean> | void;
}

export const SLASH_COMMANDS: SlashCommand[] = [
  {
    name: 'compact',
    help: 'riassume ora i messaggi vecchi della conversazione, come "Compatta ora"',
    run: (ctx) => ctx.compact(),
  },
  {
    name: 'note',
    argument: '<testo>',
    help: "salva il testo tra gli appunti, senza mandarlo all'assistente",
    keepsText: true,
    run: (ctx, text) => ctx.note(text),
  },
  {
    name: 'new',
    help: 'apre una nuova conversazione (quella di prima resta nell\'elenco)',
    run: (ctx) => ctx.newChat(),
  },
  {
    name: 'clear',
    help: 'come /new: comincia da capo, senza cancellare niente',
    run: (ctx) => ctx.newChat(),
  },
  {
    name: 'help',
    help: 'elenca i comandi',
    run: (ctx) => ctx.say(helpText()),
  },
];

/** Il testo di `/help`. */
export function helpText(commands: SlashCommand[] = SLASH_COMMANDS): string {
  return `Comandi: ${commands.map((c) => `/${c.name}${c.argument ? ` ${c.argument}` : ''} ${c.help}`).join('; ')}.`;
}

/** La barra, il nome e, dopo uno spazio o a capo, il resto. Un percorso (`/etc/hosts`) non ci sta. */
const COMMAND = /^\/([a-z][a-z-]*)(?:\s+([\s\S]*))?$/i;

function parse(text: string, commands: SlashCommand[]): { command: SlashCommand; args: string } | undefined {
  const match = COMMAND.exec(text.trim());
  if (!match) return undefined;
  const command = commands.find((c) => c.name === match[1].toLowerCase());
  const args = match[2] ?? '';
  // Un testo dopo un comando che non ne vuole (`/compact adesso`) è un messaggio
  return command && (command.argument || !args) ? { command, args } : undefined;
}

/** Il comando registrato che `text` scrive, altrimenti undefined (il testo è un messaggio). */
export function findSlashCommand(text: string, commands: SlashCommand[] = SLASH_COMMANDS): SlashCommand | undefined {
  return parse(text, commands)?.command;
}

/**
 * Esegue `text` se è un comando registrato; dice se l'ha intercettato (allora non va mandato al modello). Con una
 * promessa il campo aspetta: `false` = il testo resta.
 */
export function runSlashCommand(text: string, ctx: SlashContext, commands: SlashCommand[] = SLASH_COMMANDS): boolean | Promise<boolean> {
  const found = parse(text, commands);
  if (!found) return false;
  const { command, args } = found;
  const done = Promise.resolve(command.run(ctx, args)).then(
    (ok) => ok !== false,
    (err) => {
      console.error(`Comando /${command.name} non riuscito:`, err);
      return false;
    },
  );
  return command.keepsText ? done : true;
}
