import React, { useId } from 'react';
import { ASSISTANT_NAME_MAX, ASSISTANT_PERSONA_MAX, type AssistantSettings } from '../../../api/settings';
import { ConfirmDialog } from '../../ConfirmDialog';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { navigate } from '../../../hooks/useRoute';
import { useSettingsSection } from '../../../hooks/useSettingsSection';
import { formatRoute, isPlainClick, viewRoute } from '../../../utils/route';
import { SectionCard } from '../agent/sectionParts';
import { FieldHead } from '../channels/channelParts';
import { inputClass } from '../providers/providerStyles';

/** Scheda "Assistente": come si chiama e che carattere ha (sezione `assistant`). */
export const AssistantTab: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const id = useId();
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();
  const section = useSettingsSection<AssistantSettings>('assistant', notify);
  const persona = section.valueOf('persona');

  // Il profilo sta nella vista Memoria: il link chiude le impostazioni e ci va
  const openProfile = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!isPlainClick(e)) return;
    e.preventDefault();
    onClose();
    navigate(viewRoute('memory'));
  };

  const head = (field: 'name' | 'persona', label: string) => (
    <FieldHead htmlFor={`${id}-${field}`} label={label} testKey={field} source={section.sourceOf(field)} onReset={() => section.resetField(field)} disabled={section.busy} />
  );

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <p className="text-xs text-fg-muted leading-relaxed">
        I valori vengono dal <code>.env</code> finché non li cambi qui. Le modifiche valgono subito.
      </p>

      {feedback && (
        <div
          role={feedback.type === 'error' ? 'alert' : 'status'}
          className={`p-2 rounded-lg text-xs border break-words ${
            feedback.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
          }`}
        >
          {feedback.text}
        </div>
      )}

      <SectionCard section={section} confirm={confirm} title="Nome e carattere" testId="assistant-card" resetMessage="Nome e carattere tornano ai valori del .env." invalid={false}>
        <div className="stack-y-1 min-w-0">
          {head('name', 'Nome')}
          <input
            id={`${id}-name`}
            type="text"
            value={section.valueOf('name')}
            onChange={(e) => section.change('name', e.target.value)}
            maxLength={ASSISTANT_NAME_MAX}
            disabled={section.busy}
            autoComplete="off"
            aria-describedby={`${id}-name-hint`}
            className={inputClass}
          />
          <p id={`${id}-name-hint`} className="text-xs text-fg-muted">
            Come si chiama. Vuoto: nessun nome.
          </p>
        </div>

        <div className="stack-y-1 min-w-0">
          {head('persona', 'Carattere')}
          <textarea
            id={`${id}-persona`}
            rows={5}
            value={persona}
            onChange={(e) => section.change('persona', e.target.value)}
            maxLength={ASSISTANT_PERSONA_MAX}
            disabled={section.busy}
            aria-describedby={`${id}-persona-hint ${id}-persona-count`}
            className={`${inputClass} resize-y leading-relaxed`}
          />
          <p id={`${id}-persona-count`} className="text-right text-xs text-fg-muted tabular-nums">
            {persona.length} / {ASSISTANT_PERSONA_MAX}
          </p>
          <p id={`${id}-persona-hint`} className="text-xs text-fg-muted">
            Come vuoi che sia e che ti risponda: tono, lunghezza, cosa evitare. Arriva a ogni modello, anche a quelli cloud: non scrivere dati su di te, il controllo riconosce solo i più comuni (email, telefoni, password). Per quelli c'è il{' '}
            <a href={formatRoute(viewRoute('memory'))} onClick={openProfile} className="text-accent-text underline">
              Profilo
            </a>
            .
          </p>
        </div>
      </SectionCard>
    </div>
  );
};
