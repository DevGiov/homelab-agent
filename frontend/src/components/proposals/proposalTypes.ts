import { Bell, BookOpenCheck, Brain, CalendarPlus, CircleHelp, FolderKanban, Lightbulb, ListTodo, StickyNote, Wrench, type LucideIcon } from 'lucide-react';
import type { Proposal } from '../../api/perception';

export interface ProposalKind {
  label: string;
  icon: LucideIcon;
  /** Il pulsante dice cosa succede accettando; può dipendere dalla proposta. */
  accept: string | ((proposal: Proposal) => string);
  /** Senza data non si può accettare. */
  needsDate?: boolean;
  /** Non ha una data: «Modifica» non la chiede. */
  noDate?: boolean;
}

/** Un tipo nuovo è una riga qui; uno che manca si mostra con un nome neutro e si accetta lo stesso. */
const KINDS: Record<string, ProposalKind> = {
  task: { label: 'Da fare', icon: ListTodo, accept: "Parlane con l'assistente" },
  calendar_event: { label: 'Appuntamento', icon: CalendarPlus, accept: 'Metti in calendario', needsDate: true },
  memory: { label: 'Da ricordare', icon: Brain, accept: 'Ricorda' },
  question: { label: 'Domanda', icon: CircleHelp, accept: "Parlane con l'assistente" },
  alert: { label: 'Avviso', icon: Bell, accept: 'Ho visto' },
  note: { label: 'Appunto', icon: StickyNote, accept: 'Segnalo', noDate: true },
  project: {
    label: 'Progetto',
    icon: FolderKanban,
    accept: ({ project }) => (project ? `Aggiungi a ${project.title || project.slug}` : 'Crea il progetto'),
    noDate: true,
  },
  rule: { label: 'Regola', icon: BookOpenCheck, accept: 'Aggiungi la regola', noDate: true },
  fix: { label: 'Correzione', icon: Wrench, accept: 'Segna da fare', noDate: true },
};

const UNKNOWN: ProposalKind = { label: 'Proposta', icon: Lightbulb, accept: 'Accetta' };

export const proposalKind = (type: string): ProposalKind => (Object.hasOwn(KINDS, type) ? KINDS[type] : UNKNOWN);

export function acceptLabel(proposal: Proposal): string {
  const { accept } = proposalKind(proposal.type);
  return typeof accept === 'function' ? accept(proposal) : accept;
}
