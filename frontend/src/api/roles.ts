// Le route `/v1/roles` (docs/users/U4_ROLES_CONTRACT.md, 1, 2 e 4): i ruoli che l'amministratore crea dalla pagina.
import { http } from './http';

/** `free`: parte da solo; `ask`: diventa una richiesta all'amministratore. */
export type ToolAccess = 'free' | 'ask';

/** Ciò che si scrive di un ruolo: il corpo di `POST` e `PUT`, e nient'altro. */
export interface RoleDraft {
  label: string;
  /** Per nome esatto dello strumento. */
  tools: Record<string, ToolAccess>;
  /**
   * Per strumento, l'argomento che vale sempre il nome di gioco di chi chiede (docs/users/U6_FIXED_ARGS_CONTRACT.md).
   * Manca su un server precedente: nessuno.
   */
  fixed?: Record<string, string>;
  turns_per_day: number;
  turn_seconds: number;
  max_input_chars: number;
  max_answer_tokens: number;
  /** 0: la conversazione non si salva. */
  keep_days: number;
  /** Chi ha il ruolo può collegare il suo Telegram (docs/users/U5_TELEGRAM_CONTRACT.md, 1). */
  telegram: boolean;
  /** Il suo turno può andare avanti mentre lavora l'amministratore, se il modello ha due posti. */
  alongside: boolean;
}

export interface Role extends RoleDraft {
  id: string;
}

export interface RoleInfo extends Role {
  /** `admin` e `guest`: stanno nel codice, non si modificano e non si eliminano. */
  builtin: boolean;
  /** Quanti utenti lo hanno. */
  users: number;
}

/** Uno strumento che un ruolo può avere. */
export interface RoleTool {
  name: string;
  title: string;
  description: string;
  /** `null` per la ricerca web. */
  server: string | null;
  kind: 'read' | 'write';
  /** I soli valori che il server accetta per questo strumento: uno o entrambi. */
  access: ToolAccess[];
  /** Ciò che restituisce è classificato sopra `public`: chi ha il ruolo lo legge. */
  private: boolean;
  /** Il servizio dà dati che non può ricevere: di solito non ha ancora un livello di riservatezza. */
  one_way?: boolean;
  /** Gli argomenti di testo che un ruolo può legare a chi chiede. Manca su un server precedente: nessuno. */
  text_args?: string[];
}

export const ADMIN_ROLE = 'admin';
export const GUEST_ROLE = 'guest';

/** I limiti accettati dal server per ogni campo. */
export const ROLE_LIMITS = {
  turns_per_day: [1, 500],
  turn_seconds: [30, 600],
  max_input_chars: [200, 8000],
  max_answer_tokens: [256, 8192],
  keep_days: [0, 365],
} as const;
export const ROLE_LABEL_MAX = 40;

export const listRoles = () => http.get<{ roles: RoleInfo[]; tools: RoleTool[] }>('/roles');
export const createRole = (draft: RoleDraft) => http.post<{ role: Role }>('/roles', draft);
export const updateRole = (id: string, draft: RoleDraft) => http.put<{ role: Role }>(`/roles/${encodeURIComponent(id)}`, draft);
export const deleteRole = (id: string) => http.delete(`/roles/${encodeURIComponent(id)}`);
