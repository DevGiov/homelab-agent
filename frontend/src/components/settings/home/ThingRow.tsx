import React, { memo, useId, useState } from 'react';
import { ChevronDown, ChevronUp, Loader2 } from 'lucide-react';
import type { Thing, ThingAction, ThingChange, ThingLevel } from '../../../api/connectors';
import { Toggle } from '../../Toggle';
import { touchButtonClass, touchFieldClass, touchToggleClass } from '../touchStyles';
import { LEVELS, OFF_LABEL, levelLabel } from './levels';
import { carryOver, levelChange } from './thingLogic';

/** Gli stati più comuni del servizio, a parole; gli altri restano come arrivano. */
const STATE_WORDS: Record<string, string> = {
  on: 'acceso',
  off: 'spento',
  open: 'aperto',
  opening: 'si sta aprendo',
  closed: 'chiuso',
  closing: 'si sta chiudendo',
  locked: 'chiuso a chiave',
  unlocked: 'sbloccato',
  home: 'in casa',
  not_home: 'fuori casa',
  playing: 'in riproduzione',
  paused: 'in pausa',
  idle: 'fermo',
  docked: 'alla base',
  cleaning: 'sta pulendo',
  disarmed: 'disinserito',
  armed_home: 'inserito (in casa)',
  armed_away: 'inserito (fuori casa)',
  armed_night: 'inserito (notte)',
  unavailable: 'non raggiungibile',
  unknown: 'stato sconosciuto',
};

function actionValueText(action: ThingAction): string | null {
  const value = action.value;
  if (!value) return null;
  if (value.type === 'choice') return `tra: ${value.options.join(', ')}`;
  return `da ${value.min} a ${value.max}${value.unit ? ` ${value.unit}` : ''}`;
}

/** Perché il livello che vale è più stretto di quello scelto. */
function whyStricter(thing: Thing): string {
  if (thing.opaque) return 'il servizio non dice su cosa agisce.';
  if (thing.members.length) return 'agisce anche su altre cose, e conta la più delicata.';
  return 'da quando l\'hai scelta il suo tipo è diventato più delicato.';
}

interface ThingRowProps {
  thing: Thing;
  /** La riga vecchia di una cosa rinominata, con le regole da riportare. */
  previous?: Thing;
  saving: boolean;
  onApply: (changes: ThingChange[], success?: string) => void;
}

const ThingRowView: React.FC<ThingRowProps> = ({ thing, previous, saving, onApply }) => {
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  const { setting, status } = thing;
  // Una cosa che il servizio non ha, o non dice, si può solo spegnere
  const onlyOff = status === 'missing' || status === 'unknown';
  const stricter = setting && thing.effective_level && thing.effective_level !== setting.level ? thing.effective_level : null;
  const where = thing.area ? `${thing.name} (${thing.area})` : thing.name;
  const choose = (level: ThingLevel | null) => onApply([levelChange(thing, level)]);

  const toggleAction = (id: string, on: boolean) => {
    const actions = thing.actions.map((a) => a.id).filter((a) => (a === id ? on : setting!.actions.includes(a)));
    onApply([{ id: thing.id, level: setting!.level, actions }]);
  };

  return (
    <li className="py-2 stack-y-2 [content-visibility:auto] [contain-intrinsic-size:auto_6rem]" data-testid={`thing-${thing.id}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1 basis-40">
          <p className="text-xs font-semibold text-fg [overflow-wrap:anywhere]">{thing.name}</p>
          <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
            {thing.kind_label ?? 'tipo non disponibile'}
            {thing.state !== null && (
              <span className={thing.available ? 'text-fg' : 'text-fg-muted italic'}> · {thing.available ? STATE_WORDS[thing.state] ?? thing.state : 'non raggiungibile'}</span>
            )}
          </p>
          {(status === 'changed' || status === 'missing' || thing.renamed_from || stricter) && (
            <p className="text-xs text-amber-300 [overflow-wrap:anywhere]">
              {[
                status === 'changed' && 'Cambiata: la tua scelta non vale finché non la confermi.',
                status === 'missing' && 'Il servizio non la ha più.',
                thing.renamed_from && 'Rinominata: apri i dettagli per riportare le regole di prima.',
                stricter && `Vale come «${levelLabel(stricter)}».`,
              ]
                .filter(Boolean)
                .join(' ')}
            </p>
          )}
        </div>

        <div className="flex items-center gap-4 w-full sm:w-auto pl-3 sm:pl-0">
          <Toggle
            checked={Boolean(setting)}
            onChange={(on) => choose(on ? thing.proposed : null)}
            disabled={onlyOff && !setting}
            label={`Usa ${where}`}
            className={touchToggleClass}
          />
          <select
            aria-label={`Livello di ${where}`}
            value={setting?.level ?? ''}
            onChange={(e) => choose((e.target.value || null) as ThingLevel | null)}
            className={`${touchFieldClass} flex-1 min-w-0 sm:w-52`}
          >
            <option value="" className="bg-panel text-fg">
              {OFF_LABEL}
            </option>
            {LEVELS.map((level) => (
              <option key={level.id} value={level.id} disabled={onlyOff} className="bg-panel text-fg">
                {level.label}
                {level.id === thing.proposed ? ' (consigliato)' : ''}
              </option>
            ))}
          </select>
          {saving && <Loader2 size={14} className="animate-spin text-fg-muted shrink-0" aria-label="Salvo" />}
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            aria-controls={open ? detailsId : undefined}
            aria-label={`Dettagli di ${where}`}
            className="inline-flex items-center justify-center min-h-10 min-w-10 shrink-0 rounded-lg text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer"
          >
            {open ? <ChevronUp size={16} aria-hidden="true" /> : <ChevronDown size={16} aria-hidden="true" />}
          </button>
        </div>
      </div>

      {open && (
        <div id={detailsId} className="rounded-lg border border-border bg-bg/40 p-2.5 stack-y-2 text-xs text-fg-muted [overflow-wrap:anywhere]">
          {stricter && (
            <p className="text-amber-300">
              Hai scelto «{levelLabel(setting!.level)}» ma vale come «{levelLabel(stricter)}»: {whyStricter(thing)}
            </p>
          )}
          {thing.members.length > 0 && <p>Agisce anche su: {thing.members.join(', ')}</p>}
          {thing.opaque && <p>Il servizio non dice su cosa agisce.</p>}

          {status === 'changed' && setting && (
            <div className="stack-y-2">
              <p>Con questo nome il servizio ha ora un'altra cosa. Controlla che sia quella che vuoi.</p>
              <button type="button" disabled={saving} onClick={() => choose(setting.level)} className={touchButtonClass}>
                Va bene così
              </button>
            </div>
          )}

          {previous?.setting && (
            <div className="stack-y-2">
              <p>
                Prima si chiamava «{previous.name}». Le regole di allora: «{levelLabel(previous.setting.level)}».
              </p>
              <button type="button" disabled={saving} onClick={() => onApply(carryOver(thing, previous), 'Regole riportate.')} className={touchButtonClass}>
                Riporta le regole di prima
              </button>
            </div>
          )}

          {thing.actions.length === 0 ? (
            <p>Nessuna azione: si può solo leggere.</p>
          ) : setting?.level === 'private' ? (
            <p>Una cosa privata si legge soltanto.</p>
          ) : (
            <fieldset disabled={!setting || status !== 'ok'}>
              <legend className="font-semibold text-fg">Cosa può fare l'agente</legend>
              {!setting && <p>Accendi la cosa per scegliere le azioni.</p>}
              {thing.actions.map((action) => (
                <label key={action.id} className="flex items-center gap-2.5 min-h-10 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(setting?.actions.includes(action.id))}
                    onChange={(e) => toggleAction(action.id, e.target.checked)}
                    className="h-5 w-5 shrink-0 accent-accent"
                  />
                  <span className="text-fg">
                    {action.label}
                    {actionValueText(action) && <span className="text-fg-muted"> ({actionValueText(action)})</span>}
                  </span>
                </label>
              ))}
            </fieldset>
          )}

          <p className="font-mono">{thing.id}</p>
        </div>
      )}
    </li>
  );
};

// Con qualche centinaio di righe, scrivere nella ricerca non deve ridisegnarle tutte
export const ThingRow = memo(ThingRowView);
