import React, { useEffect, useId, useRef, useState } from 'react';
import { ArrowRight, Pencil, Trash2, Archive, ArchiveRestore } from 'lucide-react';
import { NOTE_MAX, type Note } from '../../api/notes';
import { useEnterKey } from '../../hooks/useEnterKey';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import { whenText } from '../proposals/proposalText';
import { SensitivityChip } from '../sensitivity/SensitivityChip';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../settings/touchStyles';

/** Oltre questi limiti il testo si piega, con «Mostra tutto». */
const FOLD_CHARS = 280;
const FOLD_LINES = 5;

function folded(text: string): string | null {
  const lines = text.split('\n');
  if (text.length <= FOLD_CHARS && lines.length <= FOLD_LINES) return null;
  return `${lines.slice(0, FOLD_LINES).join('\n').slice(0, FOLD_CHARS).trimEnd()}…`;
}

/** Da dove viene, a parole. Vuoto per ciò che si è scritto qui e per un'origine che non si conosce. */
function originText(note: Note): string {
  switch (note.origin) {
    case 'chat':
      return 'dalla chat';
    case 'telegram':
      return 'da Telegram';
    case 'device':
      return `da ${note.origin_name || 'un dispositivo'}`;
    case 'proposal':
      return 'da una proposta';
    default:
      return '';
  }
}

const linkClass = 'inline-flex items-center gap-1 min-h-10 font-semibold text-accent-text underline underline-offset-2 [overflow-wrap:anywhere]';

const InnerLink: React.FC<{ route: Route; open?: () => void; children: React.ReactNode }> = ({ route, open, children }) => (
  <a
    href={formatRoute(route)}
    onClick={(e) => {
      if (!isPlainClick(e)) return;
      e.preventDefault();
      if (open) open();
      else navigate(route);
    }}
    className={linkClass}
  >
    {children}
  </a>
);

export interface NoteCardProps {
  note: Note;
  /** `undefined` = questo appunto non si sceglie (è archiviato o già in un progetto). */
  selected?: boolean;
  onSelect?: (note: Note, selected: boolean) => void;
  /** È quello che c'era già quando lo si è riscritto. */
  highlighted?: boolean;
  error?: string;
  /** `false` = non è andata: il modulo si riapre con ciò che si era scritto. */
  onEdit: (note: Note, text: string) => Promise<boolean>;
  onStatus: (note: Note, status: 'open' | 'archived') => void;
  onDelete: (note: Note) => void;
  onOpenConversation: (threadId: string) => void;
}

/** Un appunto nell'elenco: il testo, da dove viene e cosa ci si può fare. */
export const NoteCard: React.FC<NoteCardProps> = ({ note, selected = false, onSelect, highlighted, error, onEdit, onStatus, onDelete, onOpenConversation }) => {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const ref = useRef<HTMLLIElement>(null);
  const short = folded(note.text);
  const used = note.status === 'used';
  const origin = originText(note);
  const when = whenText(note.created_at);
  const excerpt = note.text.slice(0, 60);

  useEffect(() => {
    if (highlighted) ref.current?.scrollIntoView?.({ block: 'nearest' });
  }, [highlighted]);

  const save = async () => {
    const text = (draft ?? '').trim();
    if (!text) return;
    setDraft(null);
    if (text === note.text) return;
    if (!(await onEdit(note, text))) setDraft(text);
  };

  const enter = useEnterKey(() => void save());

  return (
    <li
      ref={ref}
      data-testid={`note-${note.id}`}
      aria-current={highlighted ? 'true' : undefined}
      className={`rounded-xl border bg-panel/60 p-2 sm:p-3 stack-y-1 min-w-0 ${highlighted ? 'border-accent ring-2 ring-accent/50' : 'border-border'}`}
    >
      <div className="flex items-start gap-1">
        {onSelect && (
          <label className="shrink-0 min-h-10 min-w-10 flex items-center justify-center cursor-pointer">
            <input type="checkbox" checked={selected} onChange={(e) => onSelect(note, e.target.checked)} aria-label={`Scegli: ${excerpt}`} className="w-5 h-5 accent-accent cursor-pointer" />
          </label>
        )}
        <div className={`flex-1 min-w-0 stack-y-1 ${onSelect ? '' : 'pl-1'}`}>
          {highlighted && (
            <p role="status" className="text-xs font-semibold text-accent-text">
              C'era già: è questo.
            </p>
          )}
          {draft === null ? (
            <>
              <p className="pt-1 text-sm text-fg whitespace-pre-line [overflow-wrap:anywhere]">{short && !expanded ? short : note.text}</p>
              {short && (
                <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className={`${linkClass} cursor-pointer text-xs`}>
                  {expanded ? 'Mostra meno' : 'Mostra tutto'}
                </button>
              )}
            </>
          ) : (
            <div className="stack-y-2">
              <label htmlFor={`${id}-text`} className="sr-only">
                Testo dell'appunto
              </label>
              <textarea
                id={`${id}-text`}
                value={draft}
                rows={4}
                maxLength={NOTE_MAX}
                autoFocus
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setDraft(null);
                  enter.field.onKeyDown(e);
                }}
                enterKeyHint={enter.field.enterKeyHint}
                className={`${touchFieldClass} py-2 resize-y`}
              />
              <div className="flex flex-wrap gap-2">
                <button type="button" disabled={!draft.trim()} onClick={() => void save()} className={touchPrimaryClass}>
                  Salva
                </button>
                <button type="button" onClick={() => setDraft(null)} className={touchButtonClass}>
                  Annulla
                </button>
              </div>
            </div>
          )}

          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted [overflow-wrap:anywhere]">
            {when && <span>{when}</span>}
            {origin && <span>{origin}</span>}
            {(note.label === 'private' || note.label === 'secret') && <SensitivityChip tag={{ label: note.label }} />}
          </p>

          {error && (
            <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
              {error}
            </p>
          )}
        </div>
      </div>

      {/* Sotto anche alla casella: con tutta la larghezza i tre pulsanti stanno in una riga a 360 px */}
      <div className={`flex flex-wrap items-center gap-2 ${onSelect ? 'sm:pl-11' : 'pl-1'}`}>
        {note.origin === 'chat' && note.origin_thread && (
          <InnerLink route={{ view: 'chat', threadId: note.origin_thread }} open={() => onOpenConversation(note.origin_thread!)}>
            <span className="text-xs">Apri la conversazione</span>
          </InnerLink>
        )}
        {used && note.project_slug && (
          <InnerLink route={{ view: 'projects', slug: note.project_slug }}>
            <span className="text-xs">Nel progetto {note.project_slug}</span> <ArrowRight size={13} aria-hidden="true" />
          </InnerLink>
        )}
        {!used && draft === null && (
          <>
            <button type="button" onClick={() => setDraft(note.text)} className={touchButtonClass}>
              <Pencil size={14} aria-hidden="true" /> Modifica
            </button>
            {note.status === 'archived' ? (
              <button type="button" onClick={() => onStatus(note, 'open')} className={touchButtonClass}>
                <ArchiveRestore size={14} aria-hidden="true" /> Ripristina
              </button>
            ) : (
              <button type="button" onClick={() => onStatus(note, 'archived')} className={touchButtonClass}>
                <Archive size={14} aria-hidden="true" /> Archivia
              </button>
            )}
          </>
        )}
        {draft === null && (
          <button type="button" onClick={() => onDelete(note)} className={touchButtonClass}>
            <Trash2 size={14} aria-hidden="true" /> Elimina
          </button>
        )}
      </div>
    </li>
  );
};
