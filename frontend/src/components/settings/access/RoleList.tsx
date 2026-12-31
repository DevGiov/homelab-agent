import React, { useEffect, useId, useRef, useState } from 'react';
import { Copy, Pencil, Plus, Trash2 } from 'lucide-react';
import { ADMIN_ROLE, deleteRole, GUEST_ROLE, ROLE_LABEL_MAX, type RoleDraft, type RoleInfo, type RoleTool } from '../../../api/roles';
import { errorCode } from '../../../api/http';
import { useConfirm } from '../../../hooks/useConfirm';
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

/** Com'è andata l'ultima azione su un ruolo, da dire dove stava: `at` è il suo posto, per quando la sua scheda non c'è più. */
interface Outcome {
  id: string;
  at: number;
  type: 'success' | 'error';
  text: string;
}

const OutcomeLine: React.FC<{ outcome: Outcome; lineRef: React.Ref<HTMLParagraphElement> }> = ({ outcome, lineRef }) => (
  <p
    ref={lineRef}
    role={outcome.type === 'error' ? 'alert' : 'status'}
    className={`rounded-lg border p-2 text-xs [overflow-wrap:anywhere] ${
      outcome.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
    }`}
  >
    {outcome.text}
  </p>
);

interface RoleListProps {
  data: { roles: RoleInfo[]; tools: RoleTool[] } | null;
  reload: () => Promise<void>;
}

/** I ruoli: cosa può fare chi li ha. `admin` e `guest` stanno nel codice e si possono solo guardare (l'ospite anche copiare). */
export const RoleList: React.FC<RoleListProps> = ({ data, reload }) => {
  const id = useId();
  const [editing, setEditing] = useState<{ id: string | null; draft: RoleDraft } | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const line = useRef<HTMLParagraphElement>(null);
  const { confirm, dialog } = useConfirm();
  // Il pulsante che ha aperto l'editor: chiuso, il focus torna lì
  const opener = useRef<string | null>(null);

  useEffect(() => {
    if (editing || !opener.current) return;
    document.getElementById(opener.current)?.focus();
    opener.current = null;
  }, [editing]);

  // Dopo il focus: il ruolo salvato o eliminato può essere lontano dal pulsante a cui si torna
  useEffect(() => {
    if (!editing) line.current?.scrollIntoView?.({ block: 'nearest' });
  }, [outcome, editing]);

  const open = (button: string, roleId: string | null, draft: RoleDraft) => {
    opener.current = button;
    setOutcome(null);
    setEditing({ id: roleId, draft });
  };

  const remove = async (role: RoleInfo) => {
    if (!(await confirm({ message: `Eliminare il ruolo «${role.label}»?`, confirmLabel: 'Elimina' }))) return;
    setOutcome(null);
    const at = data?.roles.findIndex((r) => r.id === role.id) ?? 0;
    let type: Outcome['type'] = 'success';
    let text = `Ruolo «${role.label}» eliminato.`;
    try {
      await deleteRole(role.id);
    } catch (err) {
      type = 'error';
      if (errorCode(err) === 'in_use') text = 'Qualcuno ha questo ruolo: dai prima un altro ruolo a quegli utenti.';
      else if (errorCode(err) === 'not_found') text = `Il ruolo «${role.label}» non c'era già più.`;
      else text = `Il ruolo «${role.label}» non è stato eliminato: ${formatApiError(err)}`;
    }
    await reload();
    setOutcome({ id: role.id, at, type, text });
  };

  const guest = data?.roles.find((r) => r.id === GUEST_ROLE);
  const newButton = `${id}-new`;
  // La scheda del ruolo di cui si dice l'esito non c'è (più): la riga prende il suo posto
  const orphan = outcome && !data?.roles.some((r) => r.id === outcome.id) ? outcome : null;
  const orphanRow = orphan && (
    <li key="outcome">
      <OutcomeLine outcome={orphan} lineRef={line} />
    </li>
  );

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
          onSaved={async (saved) => {
            await reload();
            setEditing(null);
            // Un ruolo nuovo va in fondo all'elenco
            const at = data.roles.findIndex((r) => r.id === editing.id);
            setOutcome({ id: saved.id, at: at < 0 ? data.roles.length : at, type: 'success', text: `Ruolo «${saved.label}» salvato.` });
          }}
        />
      ) : (
        data && (
          <>
            <ul className="stack-y-2">
              {data.roles.map((role, index) => (
                <React.Fragment key={role.id}>
                  {orphan?.at === index && orphanRow}
                  <li data-testid={`role-${role.id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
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
                    {outcome?.id === role.id && <OutcomeLine outcome={outcome} lineRef={line} />}
                  </li>
                </React.Fragment>
              ))}
              {orphan && orphan.at >= data.roles.length && orphanRow}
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
