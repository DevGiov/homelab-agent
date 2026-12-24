import { Bell, Brain, CalendarPlus, CircleHelp, Lightbulb, ListTodo, type LucideIcon } from 'lucide-react';

export interface ProposalKind {
  label: string;
  icon: LucideIcon;
  /** Il pulsante dice cosa succede accettando. */
  accept: string;
  /** Senza data non si può accettare. */
  needsDate?: boolean;
}

/** Un tipo nuovo è una riga qui; uno che manca si mostra con un nome neutro e si accetta lo stesso. */
const KINDS: Record<string, ProposalKind> = {
  task: { label: 'Da fare', icon: ListTodo, accept: "Parlane con l'assistente" },
  calendar_event: { label: 'Appuntamento', icon: CalendarPlus, accept: 'Metti in calendario', needsDate: true },
  memory: { label: 'Da ricordare', icon: Brain, accept: 'Ricorda' },
  question: { label: 'Domanda', icon: CircleHelp, accept: "Parlane con l'assistente" },
  alert: { label: 'Avviso', icon: Bell, accept: 'Ho visto' },
};

const UNKNOWN: ProposalKind = { label: 'Proposta', icon: Lightbulb, accept: 'Accetta' };

export const proposalKind = (type: string): ProposalKind => (Object.hasOwn(KINDS, type) ? KINDS[type] : UNKNOWN);
