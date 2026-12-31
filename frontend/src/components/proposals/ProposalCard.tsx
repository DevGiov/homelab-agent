import React, { useId, useState } from 'react';
import { Loader2, Pencil, TriangleAlert } from 'lucide-react';
import type { Proposal, ProposalEdits } from '../../api/perception';
import { NoteLines } from '../notes/NoteLines';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../settings/touchStyles';
import { ProposalEvidence } from './ProposalEvidence';
import { ProposalResultLine } from './ProposalResultLine';
import { expiryText, proposalDate, repeatedText, whenText } from './proposalText';
import { acceptLabel, proposalKind } from './proposalTypes';
import type { CardState } from './useProposalList';

interface Draft {
  title: string;
  details: string;
  day: string;
  time: string;
}

const draftOf = (p: Proposal): Draft => ({ title: p.title, details: p.details, day: p.date.slice(0, 10), time: p.date.slice(11, 16) });

/** La data come la vuole il server, scritta così com'è: nessun passaggio da un fuso all'altro. */
const dateOf = ({ day, time }: Draft) => (day && time ? `${day}T${time}` : day);

/** Solo i campi toccati e cambiati: un testo non toccato resta quello nato dall'ascolto. */
function editsOf(proposal: Proposal, typed: Partial<Draft>): ProposalEdits {
  const draft = { ...draftOf(proposal), ...typed };
  const edits: ProposalEdits = {};
  if (typed.title !== undefined && draft.title.trim() !== proposal.title) edits.title = draft.title.trim();
  if (typed.details !== undefined && draft.details.trim() !== proposal.details) edits.details = draft.details.trim();
  if ((typed.day !== undefined || typed.time !== undefined) && dateOf(draft) !== proposal.date) edits.date = dateOf(draft);
  return edits;
}

/** «Da un'email di Mario: Riunione». Dopo i giorni di conservazione mittente e oggetto sono vuoti. */
const mailLine = ({ from, subject }: NonNullable<Proposal['mail']>) =>
  `Da un'email${from ? ` di ${from}` : ''}${subject ? `: ${subject}` : ''}`;

interface ProposalCardProps {
  proposal: Proposal;
  source: string;
  state: CardState;
  onAccept: (edits: ProposalEdits) => void;
  onDismiss: () => void;
  onUndo: () => void;
  onReload: () => void;
  onOpenConversation: (threadId: string) => void;
}

export const ProposalCard: React.FC<ProposalCardProps> = ({ proposal, source, state, onAccept, onDismiss, onUndo, onReload, onOpenConversation }) => {
  const id = useId();
  const kind = proposalKind(proposal.type);
  const Icon = kind.icon;
  const [modifying, setModifying] = useState(false);
  // Solo ciò che si è scritto: il resto segue la proposta, che rileggendo l'elenco può essersi arricchita
  const [typed, setTyped] = useState<Partial<Draft>>({});
  const draft = { ...draftOf(proposal), ...typed };
  const change = (field: keyof Draft, value: string) => setTyped((t) => ({ ...t, [field]: value }));
  const isProject = proposal.type === 'project';
  // Aggiungendo appunti a un progetto che c'è, titolo e obiettivo sono i suoi: non si correggono
  const editable = !(isProject && proposal.project);
  const notes = isProject && Array.isArray(proposal.notes) ? proposal.notes : [];
  const evidence = Array.isArray(proposal.evidence) ? proposal.evidence : [];

  if (state.dismissal) {
    return (
      <li className="rounded-xl border border-dashed border-border bg-panel/60 p-3 flex flex-wrap items-center justify-between gap-2">
        <p role="status" className="text-xs text-fg-muted min-w-0 [overflow-wrap:anywhere]">
          Scartata: {proposal.title}
        </p>
        {state.dismissal === 'waiting' ? (
          // Il pulsante premuto è sparito: il focus va su quello che lo annulla
          <button type="button" autoFocus onClick={onUndo} className={touchButtonClass}>
            Annulla
          </button>
        ) : (
          <Loader2 size={14} className="animate-spin text-fg-muted" aria-label="Invio in corso" />
        )}
      </li>
    );
  }

  const pending = proposal.status === 'pending';
  // Una proposta decisa o superata torna a mostrare titolo e dettagli
  const editing = modifying && editable && pending && !state.stale;
  const urgent = pending && proposal.interrupt && proposal.type === 'alert';
  const expiry = expiryText(proposal.expires_at);
  // Un appuntamento senza data si apre da solo sulla data
  const askDate = pending && ((kind.needsDate && !proposal.date) || state.error?.code === 'date_required');
  const blocked = !!state.busy || !draft.title.trim() || (!!kind.needsDate && !draft.day);

  return (
    <li
      data-testid={`proposal-${proposal.id}`}
      className={`rounded-xl border bg-panel/60 p-3 stack-y-2 ${urgent ? 'border-amber-500/70 border-l-4' : 'border-border'}`}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
        <span className="flex items-center gap-1.5 font-semibold text-accent-text">
          <Icon size={14} aria-hidden="true" /> {kind.label}
        </span>
        {urgent && (
          <span className="flex items-center gap-1 font-semibold text-amber-300">
            <TriangleAlert size={13} aria-hidden="true" /> Richiede attenzione
          </span>
        )}
        {proposal.merged > 0 && <span>{repeatedText(proposal.merged)}</span>}
      </div>

      {!editing && (
        <div className="stack-y-1">
          <h3 className="text-sm font-semibold text-fg [overflow-wrap:anywhere]">{proposal.title}</h3>
          {proposal.details && <p className="text-xs text-fg whitespace-pre-line [overflow-wrap:anywhere]">{proposal.details}</p>}
          {proposal.date ? (
            <p className="text-xs font-semibold text-fg">Quando: {proposalDate(proposal.date)}</p>
          ) : (
            proposal.date_said && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">Data detta: {proposal.date_said}</p>
          )}
        </div>
      )}

      {notes.length > 0 && <NoteLines notes={notes} label="Dagli appunti" />}
      {proposal.tool && (
        <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
          Strumento: <span className="font-mono">{proposal.tool}</span>
        </p>
      )}
      {evidence.length > 0 && <ProposalEvidence evidence={evidence} onOpenConversation={onOpenConversation} />}
      {proposal.reason && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">Perché: {proposal.reason}</p>}
      {proposal.mail && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">{mailLine(proposal.mail)}</p>}
      {proposal.quote && (
        <figure className="border-l-2 border-border pl-2">
          <figcaption className="text-xs text-fg-muted">{proposal.mail ? "Parole dell'email" : 'Parole ascoltate'}</figcaption>
          <blockquote className="text-xs italic text-fg [overflow-wrap:anywhere]">«{proposal.quote}»</blockquote>
        </figure>
      )}
      <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
        {/* Un progetto nasce dagli appunti, non da ciò che una fonte ha sentito; un'email ha già detto da chi viene */}
        {[isProject || proposal.mail ? '' : source, whenText(proposal.observed_at)].filter(Boolean).join(' · ')}
      </p>
      {expiry && <p className="text-xs text-amber-300">{expiry}</p>}

      {pending && !state.stale && (editing || askDate) && (
        <div className="stack-y-2 rounded-lg border border-border p-2">
          {editing && (
            <>
              <div className="stack-y-1">
                <label htmlFor={`${id}-title`} className="text-xs font-semibold text-fg">Titolo</label>
                <input id={`${id}-title`} value={draft.title} maxLength={120} onChange={(e) => change('title', e.target.value)} className={touchFieldClass} />
              </div>
              <div className="stack-y-1">
                <label htmlFor={`${id}-details`} className="text-xs font-semibold text-fg">{isProject ? 'Obiettivo' : 'Dettagli'}</label>
                <textarea id={`${id}-details`} value={draft.details} maxLength={600} rows={3} onChange={(e) => change('details', e.target.value)} className={`${touchFieldClass} py-2`} />
              </div>
            </>
          )}
          {askDate && !draft.day && <p className="text-xs text-fg">Scegli il giorno per metterlo in calendario.</p>}
          {(askDate || !kind.noDate) && <div className="grid grid-cols-[repeat(auto-fit,minmax(8rem,1fr))] gap-2">
            <div className="stack-y-1 min-w-0">
              <label htmlFor={`${id}-day`} className="text-xs font-semibold text-fg">Giorno</label>
              <input id={`${id}-day`} type="date" value={draft.day} onChange={(e) => change('day', e.target.value)} className={touchFieldClass} />
            </div>
            <div className="stack-y-1 min-w-0">
              <label htmlFor={`${id}-time`} className="text-xs font-semibold text-fg">Ora (facoltativa)</label>
              <input id={`${id}-time`} type="time" value={draft.time} disabled={!draft.day} onChange={(e) => change('time', e.target.value)} className={touchFieldClass} />
            </div>
          </div>}
        </div>
      )}

      {state.error && (
        <p role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2 text-xs text-rose-300 [overflow-wrap:anywhere]">
          {state.error.message}
        </p>
      )}
      {(state.stale || proposal.status === 'accepting') && (
        <div className="stack-y-2">
          {proposal.status === 'accepting' && <p role="status" className="text-xs text-fg-muted">La sto ancora accettando.</p>}
          <button type="button" onClick={onReload} className={touchButtonClass}>Aggiorna l'elenco</button>
        </div>
      )}

      {pending && !state.stale && (
        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={blocked} onClick={() => onAccept(editable ? editsOf(proposal, typed) : {})} className={`${touchPrimaryClass} py-2 max-w-full [overflow-wrap:anywhere]`}>
            {state.busy && <Loader2 size={14} className="animate-spin shrink-0" aria-hidden="true" />}
            {acceptLabel(proposal)}
          </button>
          {editable && (
            <button
              type="button"
              disabled={state.busy}
              onClick={() => {
                if (editing) setTyped({});
                setModifying(!editing);
              }}
              className={touchButtonClass}
            >
              {editing ? 'Annulla le modifiche' : (<><Pencil size={14} aria-hidden="true" /> Modifica</>)}
            </button>
          )}
          <button type="button" disabled={state.busy} onClick={onDismiss} className={touchButtonClass}>
            Scarta
          </button>
        </div>
      )}

      {proposal.status === 'accepted' && (
        <div className="stack-y-1 border-t border-border pt-2">
          {state.already && <p className="text-xs text-fg-muted">Era già stata accettata.</p>}
          <ProposalResultLine proposal={proposal} onOpenConversation={onOpenConversation} />
          {proposal.decided_at && <p className="text-xs text-fg-muted">Accettata {whenText(proposal.decided_at)}</p>}
        </div>
      )}
      {proposal.status === 'dismissed' && (
        <p className="border-t border-border pt-2 text-xs text-fg-muted">
          Scartata{proposal.decided_at ? ` ${whenText(proposal.decided_at)}` : ''}
        </p>
      )}
    </li>
  );
};
