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
