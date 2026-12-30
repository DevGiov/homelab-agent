import React, { useEffect, useId, useRef, useState } from 'react';
import { Copy, Pencil, Plus, Trash2 } from 'lucide-react';
import { ADMIN_ROLE, deleteRole, GUEST_ROLE, ROLE_LABEL_MAX, type RoleDraft, type RoleInfo, type RoleTool } from '../../../api/roles';
import { errorCode } from '../../../api/http';
import { useConfirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { ConfirmDialog } from '../../ConfirmDialog';
import { touchButtonClass, touchPrimaryClass } from '../touchStyles';
import { RoleEditor } from './RoleEditor';

/** I limiti da cui parte un ruolo nuovo, se quelli dell'ospite non si sanno. */
const START = { turns_per_day: 30, turn_seconds: 120, max_input_chars: 2000, max_answer_tokens: 2048, keep_days: 0 };
const COPY_SUFFIX = ' (copia)';

/** Il corpo da scrivere, partendo dai limiti e dagli strumenti di un ruolo che c'è. */
function draftOf(role: RoleInfo | undefined, label: string): RoleDraft {
  const limit = (key: keyof typeof START) => (typeof role?.[key] === 'number' ? role[key] : START[key]);
  return {
    label,
    tools: {},
    fixed: {},
    turns_per_day: limit('turns_per_day'),
    turn_seconds: limit('turn_seconds'),
    max_input_chars: limit('max_input_chars'),
    max_answer_tokens: limit('max_answer_tokens'),
    keep_days: limit('keep_days'),
    telegram: role?.telegram === true,
    alongside: role?.alongside === true,
  };
}

/** Gli strumenti di un ruolo, con gli argomenti che lega. */
const toolsOf = (role: RoleInfo) => ({ tools: { ...role.tools }, fixed: { ...role.fixed } });

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function summary(role: RoleInfo): string {
  const values = Object.values(role.tools);
  const free = values.filter((v) => v === 'free').length;
  const ask = values.length - free;
  const tied = Object.keys(role.fixed ?? {}).length;
  const tools = [free > 0 && plural(free, 'strumento libero', 'strumenti liberi'), ask > 0 && plural(ask, 'che chiede a te', 'che chiedono a te')];
  return [
    tools.filter(Boolean).join(', ') || 'Nessuno strumento',
    tied > 0 && `${tied} solo su chi lo chiede`,
    plural(role.turns_per_day, 'messaggio al giorno', 'messaggi al giorno'),
    role.keep_days > 0 ? `conversazioni tenute ${plural(role.keep_days, 'giorno', 'giorni')}` : 'conversazioni non salvate',
    role.telegram && 'Telegram',
    role.alongside && 'lavora insieme a te',
    plural(role.users, 'utente', 'utenti'),
  ]
    .filter(Boolean)
    .join(' · ');
}

interface RoleListProps {
  data: { roles: RoleInfo[]; tools: RoleTool[] } | null;
  notify: Notify;
  reload: () => Promise<void>;
}

/** I ruoli: cosa può fare chi li ha. `admin` e `guest` stanno nel codice e si possono solo guardare (l'ospite anche copiare). */
export const RoleList: React.FC<RoleListProps> = ({ data, notify, reload }) => {
  const id = useId();
  const [editing, setEditing] = useState<{ id: string | null; draft: RoleDraft } | null>(null);
  // Perché un ruolo non si è eliminato, accanto a quel ruolo
  const [refused, setRefused] = useState<{ id: string; message: string } | null>(null);
  const { confirm, dialog } = useConfirm();
  // Il pulsante che ha aperto l'editor: chiuso, il focus torna lì
  const opener = useRef<string | null>(null);

  useEffect(() => {
    if (editing || !opener.current) return;
    document.getElementById(opener.current)?.focus();
    opener.current = null;
  }, [editing]);

  const open = (button: string, roleId: string | null, draft: RoleDraft) => {
    opener.current = button;
    setRefused(null);
    setEditing({ id: roleId, draft });
  };

  const remove = async (role: RoleInfo) => {
    if (!(await confirm({ message: `Eliminare il ruolo «${role.label}»?`, confirmLabel: 'Elimina' }))) return;
    setRefused(null);
    try {
      await deleteRole(role.id);
      notify('success', 'Ruolo eliminato.');
    } catch (err) {
      if (errorCode(err) === 'in_use') {
        setRefused({ id: role.id, message: 'Qualcuno ha questo ruolo: dai prima un altro ruolo a quegli utenti.' });
      } else notify('error', errorCode(err) === 'not_found' ? "Quel ruolo non c'era già più." : formatApiError(err));
    }
    await reload();
  };

  const guest = data?.roles.find((r) => r.id === GUEST_ROLE);
  const newButton = `${id}-new`;

  return (
    <section aria-label="Ruoli" className="stack-y-2">
      <ConfirmDialog {...dialog} />
      <h3 className="text-xs font-semibold text-fg">Ruoli</h3>
      <p className="text-xs text-fg-muted leading-snug">
        Un ruolo dice quali strumenti ha un utente, quanto può scrivere e per quanto si tengono le sue conversazioni.
      </p>
      {editing && data ? (
        <RoleEditor
          roleId={editing.id}
          initial={editing.draft}
          tools={data.tools}
          onCancel={() => setEditing(null)}
          onSaved={async () => {
            await reload();
            setEditing(null);
            notify('success', 'Ruolo salvato.');
          }}
        />
      ) : (
        data && (
          <>
            <ul className="stack-y-2">
              {data.roles.map((role) => (
                <li key={role.id} data-testid={`role-${role.id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0 text-xs">
                      <p className="font-semibold text-fg [overflow-wrap:anywhere]">{role.label}</p>
                      <p className="text-fg-muted">{role.id === ADMIN_ROLE ? 'Il tuo ruolo: tutto, senza limiti.' : summary(role)}</p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {!role.builtin && (
                        <button
                          type="button"
                          id={`${id}-edit-${role.id}`}
                          onClick={() => open(`${id}-edit-${role.id}`, role.id, { ...draftOf(role, role.label), ...toolsOf(role) })}
                          aria-label={`Modifica il ruolo ${role.label}`}
                          className={touchButtonClass}
                        >
                          <Pencil size={14} aria-hidden="true" /> Modifica
                        </button>
                      )}
                      {role.id !== ADMIN_ROLE && (
                        <button
                          type="button"
                          id={`${id}-copy-${role.id}`}
                          onClick={() =>
                            open(`${id}-copy-${role.id}`, null, {
                              ...draftOf(role, role.label.slice(0, ROLE_LABEL_MAX - COPY_SUFFIX.length) + COPY_SUFFIX),
                              ...toolsOf(role),
                            })
                          }
                          aria-label={`Copia il ruolo ${role.label}`}
                          className={touchButtonClass}
                        >
                          <Copy size={14} aria-hidden="true" /> Copia
                        </button>
                      )}
                      {!role.builtin && (
                        <button type="button" onClick={() => remove(role)} aria-label={`Elimina il ruolo ${role.label}`} className={touchButtonClass}>
                          <Trash2 size={14} aria-hidden="true" /> Elimina
                        </button>
                      )}
                    </div>
                  </div>
                  {refused?.id === role.id && (
                    <p role="alert" className="text-xs text-rose-300">
                      {refused.message}
                    </p>
                  )}
                </li>
              ))}
            </ul>
            <button type="button" id={newButton} onClick={() => open(newButton, null, draftOf(guest, ''))} className={touchPrimaryClass}>
              <Plus size={14} aria-hidden="true" /> Nuovo ruolo
            </button>
          </>
        )
      )}
    </section>
  );
};
