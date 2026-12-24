import type { ConfirmRequest } from '../components/ConfirmDialog';

/**
 * La domanda prima di portare appunti privati in un progetto (409 `flow_denied` con `can_override`): i file di un
 * progetto stanno in un repository git, quindi è un'uscita di dati. `reason` è il testo del server.
 */
export function notesExitQuestion(reason: string): ConfirmRequest {
  return {
    title: 'Gli appunti contengono dati privati',
    message: `I file del progetto vanno nel suo repository git, e gli appunti con loro.\n${reason}`,
    confirmLabel: 'Invia lo stesso',
  };
}
