import React, { useState } from 'react';
import type { GuestStatus } from '../../api/guest';

/** Oltre questo numero per gruppo, gli strumenti si contano e si mostrano a richiesta. */
const SHOWN = 4;

const kept = (days: number) =>
  days === 0
    ? 'La conversazione non si salva e si cancella quando esci.'
    : `Le conversazioni si tengono per ${days === 1 ? '1 giorno' : `${days} giorni`}.`;

/** La riga in alto: cosa può fare questo ruolo e per quanto si tengono le conversazioni. */
export const GuestIntro: React.FC<{ status: GuestStatus }> = ({ status }) => {
  const [all, setAll] = useState(false);
  const free = status.tools.filter((t) => t.access === 'free').map((t) => t.title);
  const ask = status.tools.filter((t) => t.access === 'ask').map((t) => t.title);
  const names = (titles: string[]) =>
    all || titles.length <= SHOWN ? titles.join(', ') : `${titles.slice(0, SHOWN).join(', ')} e altri ${titles.length - SHOWN}`;
  const parts = [
    `Accesso «${status.role_label}».`,
    free.length > 0 && `Può usare: ${names(free)}.`,
    ask.length > 0 && `Con il permesso dell'amministratore: ${names(ask)}.`,
    status.tools.length === 0 && 'Può solo conversare.',
    kept(status.keep_days),
  ];
  return (
    <p className="w-full text-xs text-fg-muted [overflow-wrap:anywhere]">
      {parts.filter(Boolean).join(' ')}
      {(free.length > SHOWN || ask.length > SHOWN) && (
        <button type="button" onClick={() => setAll(!all)} aria-expanded={all} className="ml-1 py-1 underline text-fg cursor-pointer">
          {all ? 'Mostra meno' : 'Mostra tutto'}
        </button>
      )}
    </p>
  );
};
