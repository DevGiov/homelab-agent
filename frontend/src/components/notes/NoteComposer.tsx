import React, { useId, useRef, useState } from 'react';
import { Loader2, Plus } from 'lucide-react';
import { createNote, NOTE_MAX, noteErrorMessage, type Note } from '../../api/notes';
import { touchFieldClass, touchPrimaryClass } from '../settings/touchStyles';

/** Il contatore compare solo vicino al limite. */
export const COUNTER_FROM = NOTE_MAX - 200;

/** Il campo per scrivere un appunto: Invio manda, Maiusc+Invio va a capo. */
export const NoteComposer: React.FC<{ onSaved: (note: Note, created: boolean) => void }> = ({ onSaved }) => {
  const id = useId();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);

  const send = async () => {
    const sent = text.trim();
    if (!sent || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const { note, created } = await createNote(sent);
      // Ciò che si è scritto nel frattempo resta
      setText((current) => (current.trim() === sent ? '' : current));
      onSaved(note, created);
    } catch (err) {
      setError(noteErrorMessage(err, 'Appunto non salvato'));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
      className="stack-y-2"
    >
      <label htmlFor={`${id}-note`} className="sr-only">
        Nuovo appunto
      </label>
      <textarea
        id={`${id}-note`}
        value={text}
        rows={2}
        maxLength={NOTE_MAX}
        placeholder="Un'idea, un proposito, qualcosa da non perdere"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void send();
          }
        }}
        className={`${touchFieldClass} py-2 resize-y`}
      />
      <div className="flex items-center justify-end gap-3">
        {text.length >= COUNTER_FROM && (
          <span className="text-xs tabular-nums text-amber-300">
            {text.length} / {NOTE_MAX}
          </span>
        )}
        <button type="submit" disabled={busy || !text.trim()} className={touchPrimaryClass}>
          {busy ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />} Aggiungi
        </button>
      </div>
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </form>
  );
};
