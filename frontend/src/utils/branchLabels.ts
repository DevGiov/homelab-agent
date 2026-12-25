import type { ExecutorBranch } from '../api/executors';

/** Quanto un ramo si è allontanato da quello principale, a parole. */
export function branchDistance({ ahead, behind }: Pick<ExecutorBranch, 'ahead' | 'behind'>): string {
  if (!ahead && !behind) return 'nessuna differenza';
  const parts: string[] = [];
  if (ahead) parts.push(`${ahead} commit avanti`);
  if (behind) parts.push(ahead ? `${behind} indietro` : `${behind} commit indietro`);
  return parts.join(', ');
}

export const branchOption = (b: ExecutorBranch) => ({ value: b.name, label: `${b.name} (${branchDistance(b)})` });

/** I file che il sito del repository esegue quando riceve un ramo (`CI_FILES` del backend). */
const CI_FILES = ['.github/', '.gitlab-ci.yml', '.gitea/', '.forgejo/', '.circleci/', '.woodpecker', 'azure-pipelines.yml', 'Jenkinsfile'];
export const touchesCi = (paths: string[] | null | undefined): boolean => (paths ?? []).some((p) => CI_FILES.some((f) => p.startsWith(f)));
export const CI_WARNING = ' Attenzione: il ramo cambia i file della CI, che il sito può eseguire con i segreti del repository. Guardali prima.';
