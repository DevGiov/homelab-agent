import { phaseLabel, type ProjectEvent } from '../api/projects';

/** Data di un progetto (scheda e intestazione). */
export const formatDate = (iso: string): string => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('it-IT', { dateStyle: 'medium' });
};

const BY: Record<string, string> = { user: 'tu', agent: "l'agente" };

export const formatDateTime = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' });
};

/** La riga di un evento, in italiano; un tipo che non conosce lo scrive com'è. */
export function describeEvent(event: ProjectEvent): string {
  const d = event.data ?? {};
  const by = typeof d.by === 'string' ? ` (${BY[d.by] ?? d.by})` : '';
  switch (event.type) {
    case 'created':
      return 'Progetto creato';
    case 'phase':
      return `Fase: ${phaseLabel(String(d.from))} → ${phaseLabel(String(d.to))}${by}`;
    case 'file':
      return `File ${d.path}${d.commit ? ` salvato (${String(d.commit).slice(0, 7)})` : ' salvato'}${by}`;
    case 'linked':
      return d.code_repo ? `Repository di codice: ${d.code_repo}${d.code_branch ? ` (${d.code_branch})` : ''}` : 'Repository di codice scollegato';
    case 'exit_confirmed':
      return 'Uscita dei dati confermata';
    default:
      return event.type;
  }
}

