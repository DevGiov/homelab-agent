import { ApiError, errorCode } from '../api/http';

/**
 * Messaggio sicuro da renderizzare in JSX per un errore qualsiasi.
 * Gli ApiError del client HTTP portano già il `detail` del backend formattato nel `message`.
 */
export function formatApiError(err: unknown, fallbackMessage: string = 'Si è verificato un errore'): string {
  if (typeof err === 'string') return err || fallbackMessage;
  if (err instanceof Error && err.message) return err.message;
  return fallbackMessage;
}

/** L'errore di un invio. Un 409 `incognito` senza spiegazione del backend ne ha una qui. */
export function sendErrorMessage(err: unknown, fallbackMessage: string): string {
  if (err instanceof ApiError && errorCode(err) === 'incognito' && !(err.detail as { message?: unknown }).message) {
    return 'Questa conversazione è in incognito: il messaggio non è stato inviato.';
  }
  return formatApiError(err, fallbackMessage);
}
