import React, { useId, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { createProjectFromNotes, isStaleNote, noteErrorMessage, type Note } from '../../api/notes';
import { GOAL_MAX, TITLE_MAX, withExitConfirm, type ProjectSummary } from '../../api/projects';
import { useConfirm } from '../../hooks/useConfirm';
import { notesExitQuestion } from '../../utils/exitQuestion';
import { ConfirmDialog } from '../ConfirmDialog';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../settings/touchStyles';
import { NoteLines } from './NoteLines';

interface Props {
  notes: Note[];
  onCreated: (project: ProjectSummary) => void;
  /** Un appunto scelto è già in un progetto, o non c'è più. */
  onStale: (message: string) => void;
  onRemove: (id: string) => void;
  onCancel: () => void;
}

/** «Crea un progetto» dagli appunti scelti: titolo, obiettivo e, sotto, gli appunti. */
export const NotesProjectForm: React.FC<Props> = ({ notes, onCreated, onStale, onRemove, onCancel }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  const [title, setTitle] = useState('');
  const [goal, setGoal] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const answer = await withExitConfirm(
        (allowExit) =>
          createProjectFromNotes({
            note_ids: notes.map((n) => n.id),
            title: title.trim(),
            ...(goal.trim() ? { goal: goal.trim() } : {}),
            ...(allowExit ? { allow_exit: true } : {}),
          }),
        (reason) => confirm(notesExitQuestion(reason)),
      );
      if (answer) onCreated(answer.project);
    } catch (err) {
      if (isStaleNote(err)) onStale(noteErrorMessage(err));
      else setError(noteErrorMessage(err, 'Progetto non creato'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      aria-label="Progetto dagli appunti"
      onSubmit={(e) => {
        e.preventDefault();
        if (!busy && title.trim()) void submit();
      }}
      className="rounded-xl border border-accent/50 bg-panel/60 p-3 stack-y-3"
    >
      <ConfirmDialog {...dialog} />
      <div className="stack-y-1">
        <label htmlFor={`${id}-title`} className="text-xs font-semibold text-fg">
          Titolo
        </label>
        <input id={`${id}-title`} value={title} maxLength={TITLE_MAX} disabled={busy} autoFocus onChange={(e) => setTitle(e.target.value)} className={touchFieldClass} />
      </div>
      <div className="stack-y-1">
        <label htmlFor={`${id}-goal`} className="text-xs font-semibold text-fg">
          Obiettivo
        </label>
        <textarea
          id={`${id}-goal`}
          value={goal}
          rows={3}
          maxLength={GOAL_MAX}
          disabled={busy}
          placeholder="Che cosa vuoi ottenere"
          onChange={(e) => setGoal(e.target.value)}
          className={`${touchFieldClass} py-2 resize-y`}
        />
      </div>
      <NoteLines notes={notes} label="Appunti scelti" onRemove={busy ? undefined : onRemove} />
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy || !title.trim()} className={touchPrimaryClass}>
          {busy && <Loader2 size={14} className="animate-spin" aria-hidden="true" />} Crea il progetto
        </button>
        <button type="button" disabled={busy} onClick={onCancel} className={touchButtonClass}>
          Chiudi
        </button>
      </div>
    </form>
  );
};
