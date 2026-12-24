import { useCallback, useEffect, useRef, useState } from 'react';
import { changeNote, deleteNote, isStaleNote, listNotes, noteErrorMessage, type Note, type NoteStatus } from '../../api/notes';
import { notifyNotesChanged } from '../../hooks/noteEvents';
import { formatApiError } from '../../utils/error';

export const NOTES_PAGE = 50;

interface Loaded {
  status: NoteStatus;
  items: Note[];
  total: number;
}

/** Il più recente per primo, come li dà il server. */
const insert = (items: Note[], note: Note) =>
  [...items.filter((n) => n.id !== note.id), note].sort((a, b) => b.created_at.localeCompare(a.created_at));

/**
 * L'elenco degli appunti di un filtro e di una ricerca, a pagine, e le azioni su ognuno. Ogni azione si vede subito e
 * torna com'era se il server dice di no.
 */
export function useNotes(status: NoteStatus, query: string) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  // Una lettura superata (altro filtro, altra ricerca) non scrive sopra quella nuova
  const sequence = useRef(0);
  const inFlight = useRef(false);

  const fetchPage = useCallback(
    async (offset: number) => {
      const mine = ++sequence.current;
      inFlight.current = true;
      setLoading(true);
      setLoadError(null);
      try {
        const page = await listNotes({ status, query, limit: NOTES_PAGE, offset });
        if (mine !== sequence.current) return;
        setLoaded((current) => {
          if (offset === 0 || !current) return { status, items: page.notes, total: page.total };
          const known = new Set(current.items.map((n) => n.id));
          return { status, items: [...current.items, ...page.notes.filter((n) => !known.has(n.id))], total: page.total };
        });
      } catch (err) {
        if (mine !== sequence.current) return;
        // I risultati di un'altra ricerca non restano sotto il messaggio come se fossero questi
        if (offset === 0) setLoaded(null);
        setLoadError(formatApiError(err));
      } finally {
        if (mine === sequence.current) {
          inFlight.current = false;
          setLoading(false);
        }
      }
    },
    [status, query],
  );

  const reload = useCallback(() => {
    setErrors({});
    return fetchPage(0);
  }, [fetchPage]);

  useEffect(() => {
    setNotice(null);
    void reload();
  }, [reload]);

  const items = loaded?.status === status ? loaded.items : [];
  const total = loaded?.status === status ? loaded.total : 0;

  const patch = useCallback((change: (items: Note[]) => Note[], delta = 0) => {
    setLoaded((current) => current && { ...current, items: change(current.items), total: current.total + delta });
  }, []);

  const setError = useCallback((id: string, message: string | null) => {
    setErrors(({ [id]: _previous, ...rest }) => (message ? { ...rest, [id]: message } : rest));
  }, []);

  /** Un'azione non riuscita: l'appunto torna com'era; se l'elenco è vecchio lo si rilegge. */
  const failed = useCallback(
    (id: string, err: unknown, fallback: string) => {
      if (isStaleNote(err)) {
        setNotice(noteErrorMessage(err));
        void reload();
        notifyNotesChanged();
      } else setError(id, noteErrorMessage(err, fallback));
    },
    [reload, setError],
  );

  const edit = async (note: Note, text: string): Promise<boolean> => {
    setError(note.id, null);
    patch((list) => list.map((n) => (n.id === note.id ? { ...n, text } : n)));
    try {
      const saved = await changeNote(note.id, { text });
      patch((list) => list.map((n) => (n.id === note.id ? saved : n)));
      return true;
    } catch (err) {
      patch((list) => list.map((n) => (n.id === note.id ? note : n)));
      failed(note.id, err, 'Appunto non salvato');
      return false;
    }
  };

  /** L'appunto esce subito da questo elenco (archiviato, ripristinato, eliminato) e ci torna se non riesce. */
  const leave = async (note: Note, send: () => Promise<unknown>, fallback: string): Promise<boolean> => {
    const mine = sequence.current;
    // Quello in evidenza può non essere tra i caricati: conta nel totale, ma nell'elenco non va messo
    const listed = items.some((n) => n.id === note.id);
    setError(note.id, null);
    patch((list) => list.filter((n) => n.id !== note.id), -1);
    try {
      await send();
      notifyNotesChanged();
      return true;
    } catch (err) {
      // Se nel frattempo si è riletto, l'elenco nuovo lo ha già
      if (mine === sequence.current) patch((list) => (listed ? insert(list, note) : list), 1);
      failed(note.id, err, fallback);
      return false;
    }
  };

  const setStatus = (note: Note, next: 'open' | 'archived') =>
    leave(note, () => changeNote(note.id, { status: next }), next === 'archived' ? 'Appunto non archiviato' : 'Appunto non ripristinato');

  const remove = (note: Note) => leave(note, () => deleteNote(note.id), 'Appunto non eliminato');

  /** Un appunto appena scritto: in cima, senza rileggere. Se una lettura è in viaggio la si rifà. */
  const prepend = useCallback(
    (note: Note) => {
      if (inFlight.current) void reload();
      else setLoaded((current) => current && { ...current, items: [note, ...current.items.filter((n) => n.id !== note.id)], total: current.total + 1 });
    },
    [reload],
  );

  return {
    items,
    total,
    loading,
    loadError,
    notice,
    setNotice,
    errors,
    hasMore: items.length < total,
    reload,
    loadMore: () => fetchPage(items.length),
    edit,
    setStatus,
    remove,
    prepend,
  };
}
