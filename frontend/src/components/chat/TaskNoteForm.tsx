import React, { useState } from 'react';
import { Send } from 'lucide-react';
import { isActiveTask, NOTE_MAX_LENGTH, type TaskStatus } from '../../api/tasks';

interface TaskNoteFormProps {
  taskId: string;
  status: TaskStatus;
  /** Un altro comando del task è in corso. */
  busy?: boolean;
  /** Invia la nota. `accepted`: il backend l'ha accettata (l'errore lo mostra chi la invia, come per gli altri comandi); `notice`: è salvata ma non arriva all'esecutore, e perché. */
  onSend: (text: string) => Promise<{ accepted: boolean; notice?: string | null }>;
}

/** Campo "Aggiungi una nota" della scheda: c'è solo finché il task è attivo (a uno finito il backend risponde 409 `task_finished`). */
export const TaskNoteForm: React.FC<TaskNoteFormProps> = ({ taskId, status, busy, onSend }) => {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState('');
  const [warning, setWarning] = useState(false);
  const inputId = `task-note-${taskId}`;
  const trimmed = text.trim();
  const active = isActiveTask(status);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!active || sending || busy || trimmed.length === 0 || trimmed.length > NOTE_MAX_LENGTH) return;
    setSending(true);
    setNotice('');
    setWarning(false);
    try {
      const result = await onSend(trimmed);
      if (result.accepted) {
        setText('');
        // Salvata ma non arrivata all'esecutore: lo dice, con il motivo, invece di "Nota aggiunta."
        setNotice(result.notice ?? 'Nota aggiunta.');
        setWarning(!!result.notice);
      }
    } finally {
      setSending(false);
    }
  };

  if (!active) return null;

  return (
    <form onSubmit={submit} className="stack-y-1" aria-label="Nota per il task">
      <label htmlFor={inputId} className="text-xs text-fg-muted">
        Aggiungi una nota
      </label>
      <div className="flex flex-wrap items-center gap-1.5">
        <input
          id={inputId}
          type="text"
          value={text}
          maxLength={NOTE_MAX_LENGTH}
          disabled={sending}
          onChange={(e) => {
            setText(e.target.value);
            setNotice('');
            setWarning(false);
          }}
          className="flex-1 min-w-0 basis-40 px-2 py-1 rounded-lg border border-border bg-panel text-fg text-base sm:text-xs focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-50"
        />
        <button
          type="submit"
          disabled={sending || busy || trimmed.length === 0}
          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border text-xs text-fg-muted hover:text-fg hover:bg-panel-hover transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-accent"
        >
          <Send size={12} aria-hidden="true" /> Invia nota
        </button>
      </div>
      <p aria-live="polite" className={`text-xs empty:hidden [overflow-wrap:anywhere] ${warning ? 'text-amber-300' : 'text-fg-muted'}`}>
        {notice}
      </p>
    </form>
  );
};
