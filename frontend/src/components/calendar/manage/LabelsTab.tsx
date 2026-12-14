import React, { useState } from 'react';
import { Edit2, Plus, Save, Trash2 } from 'lucide-react';
import { calendarApi, type CalendarLabel } from '../../../api/calendar';
import { useConfirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { LABEL_NAME_MAX, LABEL_PALETTE, paletteColorName } from '../../../utils/calendarLabels';
import { formatApiError } from '../../../utils/error';
import { ConfirmDialog } from '../../ConfirmDialog';
import { ColorPicker } from './ColorPicker';
import { inputClass, labelClass, submitClass } from './formStyles';

interface LabelsTabProps {
  labels: CalendarLabel[];
  notify: Notify;
  /** Dopo una modifica: le etichette e gli eventi (il loro colore) vanno riletti. */
  onChanged: () => void;
}

const PALETTE_COLORS = LABEL_PALETTE.map((entry) => entry.color);
const sameName = (a: string, b: string) => a.trim().toLocaleLowerCase('it') === b.trim().toLocaleLowerCase('it');

/** Etichette degli eventi: nome e colore della tavolozza. Elenco con rinomina e colore in linea, aggiunta, eliminazione con conferma. */
export const LabelsTab: React.FC<LabelsTabProps> = ({ labels, notify, onChanged }) => {
  const [newName, setNewName] = useState('');
  const [newColor, setNewColor] = useState(LABEL_PALETTE[5].color);
  const [editing, setEditing] = useState<{ id: string; name: string; color: string } | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  const run = async (action: () => Promise<unknown>, success: string, failure: string) => {
    setIsBusy(true);
    try {
      await action();
      notify('success', success);
      onChanged();
      return true;
    } catch (err) {
      notify('error', formatApiError(err, failure));
      return false;
    } finally {
      setIsBusy(false);
    }
  };

  const validName = (name: string, exceptId?: string) => {
    if (!name.trim()) return 'Specifica un nome per l\'etichetta.';
    if (name.trim().length > LABEL_NAME_MAX) return `Il nome può avere al massimo ${LABEL_NAME_MAX} caratteri.`;
    if (labels.some((l) => l.id !== exceptId && sameName(l.name, name))) return `Esiste già un'etichetta '${name.trim()}'.`;
    return null;
  };

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    const problem = validName(newName);
    if (problem) return notify('error', problem);
    const ok = await run(() => calendarApi.createLabel({ name: newName.trim(), color: newColor }), `Etichetta '${newName.trim()}' creata.`, 'Errore creazione etichetta.');
    if (ok) setNewName('');
  };

  const saveEditing = async () => {
    if (!editing) return;
    const problem = validName(editing.name, editing.id);
    if (problem) return notify('error', problem);
    const ok = await run(
      () => calendarApi.updateLabel(editing.id, { name: editing.name.trim(), color: editing.color }),
      'Etichetta aggiornata.',
      'Errore salvataggio etichetta.'
    );
    if (ok) setEditing(null);
  };

  const remove = async (label: CalendarLabel) => {
    const used = label.event_count ? ` Gli eventi che la usano (${label.event_count}) restano, col colore del loro calendario.` : '';
    if (!(await confirm({ message: `Eliminare l'etichetta '${label.name}'?${used}` }))) return;
    if (editing?.id === label.id) setEditing(null);
    run(() => calendarApi.deleteLabel(label.id), `Etichetta '${label.name}' eliminata.`, 'Errore eliminazione etichetta.');
  };

  return (
    <div className="stack-y-4">
      <ConfirmDialog {...dialog} />
      <p className="text-xs text-fg-muted">
        Un'etichetta raggruppa gli eventi dello stesso genere (es. «Lavoro teatro»): il suo colore sostituisce quello del calendario. Un evento ne ha
        al massimo una, e anche l'agente la sceglie per nome.
      </p>

      <form onSubmit={add} className="p-3.5 border border-border/70 rounded-xl bg-panel-header/20 stack-y-3">
        <div>
          <label htmlFor="new-label-name" className={labelClass}>
            Nuova etichetta
          </label>
          <input
            id="new-label-name"
            type="text"
            value={newName}
            maxLength={LABEL_NAME_MAX}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="es. Lavoro teatro, Palestra, Famiglia..."
            className={`${inputClass} py-2.5`}
          />
        </div>
        <ColorPicker value={newColor} onChange={setNewColor} colors={PALETTE_COLORS} colorName={paletteColorName} allowCustom={false} />
        <button type="submit" disabled={isBusy} className={submitClass}>
          <Plus size={14} />
          <span>Aggiungi etichetta</span>
        </button>
      </form>

      {labels.length === 0 ? (
        <p className="text-xs text-fg-muted italic">Nessuna etichetta: gli eventi hanno il colore del loro calendario.</p>
      ) : (
        <ul className="stack-divide-y stack-divide-border/50 border border-border/70 rounded-xl overflow-hidden bg-panel-header/20" aria-label="Etichette">
          {labels.map((label) => {
            const isEditing = editing?.id === label.id;
            return (
              <li key={label.id} className="p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-panel-hover/30 transition">
                {isEditing ? (
                  <div className="stack-y-2 min-w-0 flex-1">
                    <input
                      type="text"
                      aria-label={`Nome dell'etichetta ${label.name}`}
                      value={editing.name}
                      maxLength={LABEL_NAME_MAX}
                      onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                      className="w-full px-2.5 py-1 text-xs bg-input-bg text-fg border border-input-border rounded-lg focus:border-accent"
                    />
                    <ColorPicker
                      value={editing.color}
                      onChange={(color) => setEditing({ ...editing, color })}
                      colors={PALETTE_COLORS}
                      colorName={paletteColorName}
                      allowCustom={false}
                    />
                  </div>
                ) : (
                  <div className="flex items-center gap-3 min-w-0 flex-1">
                    <span className="w-3.5 h-3.5 rounded-full shrink-0 shadow-xs" style={{ backgroundColor: label.color }} aria-hidden="true" />
                    <span className="font-semibold text-xs text-fg truncate">{label.name}</span>
                    <span className="text-xs text-fg-muted">{paletteColorName(label.color)}</span>
                  </div>
                )}

                <div className="flex items-center justify-end gap-2 shrink-0">
                  {label.event_count !== undefined && (
                    <span className="text-xs text-fg-muted bg-panel px-2 py-1 rounded-lg border border-border/60">
                      {label.event_count} {label.event_count === 1 ? 'evento' : 'eventi'}
                    </span>
                  )}
                  {isEditing ? (
                    <button
                      type="button"
                      onClick={saveEditing}
                      disabled={isBusy}
                      aria-label="Salva modifiche"
                      className="p-1.5 bg-accent hover:bg-accent-hover text-accent-contrast rounded-lg text-xs flex items-center gap-1 transition cursor-pointer"
                      title="Salva modifiche"
                    >
                      <Save size={14} />
                      <span className="text-xs">Salva</span>
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setEditing({ id: label.id, name: label.name, color: label.color })}
                      aria-label={`Modifica l'etichetta ${label.name}`}
                      className="p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-lg transition cursor-pointer"
                      title="Modifica nome e colore"
                    >
                      <Edit2 size={14} />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => remove(label)}
                    disabled={isBusy}
                    aria-label={`Elimina l'etichetta ${label.name}`}
                    className="p-1.5 text-rose-400 hover:text-rose-300 hover:bg-rose-500/10 rounded-lg transition disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer"
                    title="Elimina etichetta"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
};
