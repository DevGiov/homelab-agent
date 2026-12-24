import type { ThingLevel } from '../../../api/connectors';

/** I livelli di una cosa, dal meno stretto: nome e una riga che dice cosa succede (docs/home/HOME_DESIGN.md, 1 e 3). */
export const LEVELS: ReadonlyArray<{ id: ThingLevel; label: string; help: string }> = [
  {
    id: 'free',
    label: 'Libera',
    help: "l'agente la usa senza chiedere. Chiede solo con la sicurezza «Safest» o in una chat isolata.",
  },
  {
    id: 'confirm',
    label: 'Con conferma',
    help: 'chiede prima di agire. Non chiede se le hai già detto di sì per quella chat o per sempre, o con la sicurezza «Dangerous»; con «Auto» può bastare il controllo automatico.',
  },
  {
    id: 'private',
    label: 'Privata',
    help: "l'agente può solo leggerla, e ciò che legge è un dato privato.",
  },
  {
    id: 'protected',
    label: 'Protetta',
    help: 'chiede conferma ogni volta, da uno schermo ed entro 2 minuti, mai a voce. Anche il suo stato è un dato privato.',
  },
];

export const OFF_LABEL = 'Spenta';
export const OFF_HELP = "per l'agente non esiste.";

export const levelLabel = (level: ThingLevel) => LEVELS.find((l) => l.id === level)?.label ?? level;
