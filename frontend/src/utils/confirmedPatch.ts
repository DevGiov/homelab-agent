import { ApiError } from '../api/http';
import type { Confirm } from '../hooks/useConfirm';

/**
 * Una modifica delle impostazioni che può volere conferma: su 409 `confirm_required` mostra il motivo del backend e, se
 * l'utente accetta, la ripete con `confirm: true`. `null` se l'utente annulla; ogni altro errore passa al chiamante.
 */
export async function confirmedPatch<T>(send: (confirm?: true) => Promise<T>, confirm: Confirm): Promise<T | null> {
  try {
    return await send();
  } catch (err) {
    const detail = err instanceof ApiError && err.status === 409 ? (err.detail as { code?: unknown; message?: unknown } | null) : null;
    if (detail?.code !== 'confirm_required') throw err;
    const reason = typeof detail.message === 'string' && detail.message.trim() ? detail.message.trim() : 'Questa modifica va confermata.';
    return (await confirm({ message: `${reason} Confermi?`, confirmLabel: 'Conferma' })) ? send(true) : null;
  }
}
