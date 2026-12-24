import React, { useCallback, useEffect, useId, useState } from 'react';
import { Loader2 } from 'lucide-react';
import type { Note, NoteStatus } from '../../api/notes';
import { notifyNotesChanged } from '../../hooks/noteEvents';
import { useConfirm } from '../../hooks/useConfirm';
import { navigate } from '../../hooks/useRoute';
import { ConfirmDialog } from '../ConfirmDialog';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../settings/touchStyles';
import { NoteCard } from './NoteCard';
import { NoteComposer } from './NoteComposer';
import { NotesProjectForm } from './NotesProjectForm';
import { SuggestProjects } from './SuggestProjects';
import { useNotes } from './useNotes';

/** La ricerca parte quando si smette di scrivere. */
export const SEARCH_DELAY_MS = 300;

const FILTERS: Array<[NoteStatus, string]> = [
  ['open', 'Aperti'],
  ['used', 'Nei progetti'],
  ['archived', 'Archiviati'],
];

const EMPTY: Record<Exclude<NoteStatus, 'open'>, string> = {
  used: 'Nessun appunto è in un progetto.',
  archived: 'Nessun appunto archiviato.',
};

/** Che cos'è un appunto e come se ne fa uno, quando non ce ne sono. */
const NoNotes: React.FC = () => (
  <div className="py-10 px-2 flex flex-col items-center gap-2 text-center text-xs text-fg-muted leading-relaxed">
    <p className="text-sm font-semibold text-fg">Nessun appunto aperto</p>
    <p className="max-w-sm">
      Un appunto è qualcosa su cui tornare: un'idea, un proposito, un'informazione utile. Non chiede niente e non scade. Quando
      più appunti parlano della stessa cosa possono diventare un progetto.
    </p>
    <p className="max-w-sm">
      Se ne fa uno in tre modi: scrivendolo qui sopra, con <code className="font-mono text-fg">/note</code> seguito dal testo
      nella chat, oppure chiedendo all'assistente di segnarlo.
    </p>
  </div>
);

/** La scheda «Appunti» della pagina Progetti. */
export const NotesTab: React.FC<{ onOpenConversation: (threadId: string) => void }> = ({ onOpenConversation }) => {
  const id = useId();
  const [status, setStatus] = useState<NoteStatus>('open');
  const [typed, setTyped] = useState('');
  const [query, setQuery] = useState('');
  // Gli appunti scelti restano anche cambiando ricerca o caricandone altri
  const [chosen, setChosen] = useState<ReadonlyMap<string, Note>>(new Map());
  const [creating, setCreating] = useState(false);
  // Quello che c'era già: si evidenzia, e se non è tra quelli caricati sta in cima
  const [existing, setExisting] = useState<Note | null>(null);
  const list = useNotes(status, query);
  const { confirm, dialog } = useConfirm();

  useEffect(() => {
    const timer = setTimeout(() => setQuery(typed.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [typed]);

  const choose = useCallback((note: Note, selected: boolean) => {
    setChosen((current) => {
      const next = new Map(current);
      if (selected) next.set(note.id, note);
      else next.delete(note.id);
      return next;
    });
  }, []);
  const unchoose = (noteId: string) => setChosen((current) => new Map([...current].filter(([key]) => key !== noteId)));
  const clearChoice = () => {
    setChosen(new Map());
    setCreating(false);
  };
  // Senza più appunti scelti il modulo si chiude, e non si riapre da solo alla scelta dopo
  useEffect(() => {
    if (chosen.size === 0) setCreating(false);
  }, [chosen]);

  const saved = (note: Note, created: boolean) => {
    notifyNotesChanged();
    setExisting(created ? null : note);
    setTyped('');
    if (status !== 'open' || query) {
      // Si torna dove lo si vede: cambiando filtro o ricerca l'elenco si rilegge
      setStatus('open');
      setQuery('');
    } else if (created) list.prepend(note);
  };

  const edit = async (note: Note, text: string) => {
    const ok = await list.edit(note, text);
    // Il testo dell'appunto scelto, sotto il modulo, è quello salvato
    if (ok) setChosen((current) => (current.has(note.id) ? new Map(current).set(note.id, { ...note, text }) : current));
    if (ok) setExisting((current) => (current?.id === note.id ? { ...current, text } : current));
    return ok;
  };

  /**
   * L'appunto esce dall'elenco. Se è quello in evidenza: tra i caricati si toglie subito l'evidenza (ricomparirebbe in
   * cima), altrimenti solo quando è andata, o sparirebbe con il suo errore.
   */
  const leaving = async (note: Note, act: () => Promise<boolean>) => {
    const highlighted = existing?.id === note.id;
    if (highlighted && list.items.some((n) => n.id === note.id)) setExisting(null);
    const ok = await act();
    if (ok && highlighted) setExisting(null);
    return ok;
  };

  const changeStatus = async (note: Note, next: 'open' | 'archived') => {
    if ((await leaving(note, () => list.setStatus(note, next))) && next === 'archived') unchoose(note.id);
  };

  const remove = async (note: Note) => {
    const sure = await confirm({ title: 'Eliminare questo appunto?', message: `«${note.text.slice(0, 120)}»\nNon si può annullare.` });
    if (!sure) return;
    if (await leaving(note, () => list.remove(note))) unchoose(note.id);
  };

  const pinned = existing && status === 'open' && !query && !list.items.some((n) => n.id === existing.id);
  const shown = pinned ? [existing, ...list.items] : list.items;
  const selectable = status === 'open';

  return (
    <div className="stack-y-3 max-w-2xl mx-auto min-w-0">
      <ConfirmDialog {...dialog} />

      {creating && chosen.size > 0 && (
        <NotesProjectForm
          notes={[...chosen.values()]}
          onRemove={unchoose}
          onCancel={() => setCreating(false)}
          onStale={(message) => {
            clearChoice();
            void list.reload().then(() => list.setNotice(`${message} Scegli di nuovo.`));
            notifyNotesChanged();
          }}
          onCreated={(project) => {
            clearChoice();
            notifyNotesChanged();
            navigate({ view: 'projects', slug: project.slug });
          }}
        />
      )}
      {/* Resta anche con il modulo aperto: ciò che vi si stava scrivendo non va perso */}
      <NoteComposer onSaved={saved} />

      <SuggestProjects />

      <div className="stack-y-2">
        <label htmlFor={`${id}-search`} className="sr-only">
          Cerca negli appunti
        </label>
        <input id={`${id}-search`} type="search" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Cerca negli appunti" className={touchFieldClass} />
        <div role="group" aria-label="Quali appunti" className="flex flex-wrap gap-2">
          {FILTERS.map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={status === value}
              onClick={() => {
                setStatus(value);
                setExisting(null);
              }}
              className={`${touchButtonClass} ${status === value ? 'border-accent bg-accent/15 font-semibold' : ''}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {list.notice && (
        <p role="alert" className="text-xs text-amber-300 [overflow-wrap:anywhere]">
          {list.notice}
        </p>
      )}
      {list.loadError && (
        <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
          <p className="[overflow-wrap:anywhere]">Appunti non caricati: {list.loadError}</p>
          <button type="button" onClick={() => void list.reload()} className={touchButtonClass}>
            Riprova
          </button>
        </div>
      )}

      {shown.length > 0 && (
        <ul aria-label="Appunti" className="stack-y-2">
          {shown.map((note) => (
            <NoteCard
              key={note.id}
              note={note}
              selected={chosen.has(note.id)}
              onSelect={selectable && note.status === 'open' ? choose : undefined}
              highlighted={existing?.id === note.id}
              error={list.errors[note.id]}
              onEdit={edit}
              onStatus={(n, next) => void changeStatus(n, next)}
              onDelete={(n) => void remove(n)}
              onOpenConversation={onOpenConversation}
            />
          ))}
        </ul>
      )}

      {list.loading && (
        <p className="flex items-center justify-center gap-2 py-3 text-xs text-fg-muted">
          <Loader2 size={14} className="animate-spin" aria-hidden="true" /> Caricamento...
        </p>
      )}

      {!list.loading && !list.loadError && shown.length === 0 && !list.hasMore &&
        (query ? (
          <p className="py-10 text-center text-xs text-fg-muted">Nessun appunto con queste parole.</p>
        ) : status === 'open' ? (
          <NoNotes />
        ) : (
          <p className="py-10 text-center text-xs text-fg-muted">{EMPTY[status]}</p>
        ))}

      {list.hasMore && (
        <button type="button" onClick={() => void list.loadMore()} disabled={list.loading} className={`w-full ${touchButtonClass}`}>
          Mostra altri
        </button>
      )}

      {chosen.size > 0 && !creating && (
        <div role="region" aria-label="Appunti scelti" className="sticky bottom-0 z-10 rounded-xl border border-accent/50 bg-panel p-2 shadow-xl flex flex-wrap items-center gap-2">
          <p className="text-xs font-semibold text-fg mr-auto">{chosen.size === 1 ? '1 scelto' : `${chosen.size} scelti`}</p>
          <button type="button" onClick={clearChoice} className={touchButtonClass}>
            Annulla la scelta
          </button>
          <button type="button" onClick={() => setCreating(true)} className={touchPrimaryClass}>
            Crea un progetto
          </button>
        </div>
      )}
    </div>
  );
};
