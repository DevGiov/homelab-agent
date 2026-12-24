import React, { useState } from 'react';
import { Loader2, Sparkles } from 'lucide-react';
import { noteErrorMessage, suggestProjects } from '../../api/notes';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, viewRoute } from '../../utils/route';
import { touchButtonClass } from '../settings/touchStyles';

type Answer = { text: string; proposals?: boolean; failed?: boolean };

const PROPOSALS = viewRoute('proposals');

/** «Cerca progetti negli appunti»: la ricerca gira da sola, e ciò che trova arriva tra le proposte. */
export const SuggestProjects: React.FC = () => {
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Answer | null>(null);

  const search = async () => {
    setBusy(true);
    setAnswer(null);
    try {
      const { started, reason } = await suggestProjects();
      if (started) setAnswer({ text: 'Sto cercando. Quello che trovo sarà in Proposte.', proposals: true });
      else if (reason === 'running') setAnswer({ text: 'Sto già cercando. Quello che trovo sarà in Proposte.', proposals: true });
      else if (reason === 'too_few') setAnswer({ text: 'Servono almeno due appunti aperti per cercare un progetto.' });
      else setAnswer({ text: 'La ricerca non è partita.', failed: true });
    } catch (err) {
      setAnswer({ text: noteErrorMessage(err, 'La ricerca non è partita'), failed: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack-y-1">
      <button type="button" disabled={busy} onClick={() => void search()} className={touchButtonClass}>
        {busy ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <Sparkles size={14} aria-hidden="true" />} Cerca progetti negli appunti
      </button>
      {answer && (
        <div className="flex flex-wrap items-center gap-x-3 text-xs">
          <p role={answer.failed ? 'alert' : 'status'} className={`[overflow-wrap:anywhere] ${answer.failed ? 'text-rose-300' : 'text-fg'}`}>
            {answer.text}
          </p>
          {answer.proposals && (
            <a
              href={formatRoute(PROPOSALS)}
              onClick={(e) => {
                if (!isPlainClick(e)) return;
                e.preventDefault();
                navigate(PROPOSALS);
              }}
              className="inline-flex items-center min-h-10 font-semibold text-accent-text underline underline-offset-2"
            >
              Apri le proposte
            </a>
          )}
        </div>
      )}
    </div>
  );
};
