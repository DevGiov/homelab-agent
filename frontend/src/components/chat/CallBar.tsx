import React, { useEffect, useState } from 'react';
import { Mic, MicOff, PhoneOff } from 'lucide-react';
import type { ActiveCall, CallState } from '../../hooks/useCall';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { clock } from '../../utils/clock';

const LABELS: Record<CallState, string> = {
  connecting: 'Collegamento...',
  preparing: 'Preparo la voce...',
  listening: 'Ti ascolto',
  hearing: 'Ti sento',
  thinking: 'Ci penso',
  speaking: 'Sto parlando',
};

const DOTS: Record<CallState, string> = {
  connecting: 'bg-fg-muted animate-pulse',
  preparing: 'bg-fg-muted animate-pulse',
  listening: 'bg-emerald-500',
  hearing: 'bg-emerald-500 animate-pulse',
  thinking: 'bg-amber-500 animate-pulse',
  speaking: 'bg-accent animate-pulse',
};

/** La chiamata in corso, sopra il campo: a chi tocca, le ultime parole capite, il microfono e la chiusura. */
export const CallBar: React.FC<{ call: ActiveCall; onToggleMute: () => void; onHangUp: () => void }> = ({ call, onToggleMute, onHangUp }) => {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const mute = call.muted ? 'Riattiva il microfono' : 'Silenzia il microfono';

  return (
    <div role="group" aria-label="Chiamata in corso" className="max-w-4xl mx-auto w-full flex items-center gap-3 rounded-xl border border-accent/40 bg-accent/10 px-3 py-2">
      <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${DOTS[call.state]}`} aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="text-xs font-medium text-fg">
          {call.muted && (call.state === 'listening' || call.state === 'hearing') ? 'Microfono silenziato' : LABELS[call.state]}
          <span className="ml-2 font-normal text-fg-muted tabular-nums" aria-hidden="true">
            {clock(Math.max(0, Math.floor((now - call.startedAt) / 1000)))}
          </span>
        </p>
        {call.heard && (
          <p className="text-xs text-fg-muted truncate" title={call.heard}>
            {call.ignored && 'Ignorato: '}«{call.heard}»
          </p>
        )}
        {call.original && (
          <p className="text-xs text-fg-muted truncate" title={call.original}>
            Sentito: «{call.original}»
          </p>
        )}
        {call.keepsAudio && <p className="text-xs text-amber-300">Audio conservato per un giorno</p>}
      </div>
      <button
        type="button"
        onClick={onToggleMute}
        aria-pressed={call.muted}
        aria-label={mute}
        title={mute}
        className={`p-2 rounded-lg transition cursor-pointer ${call.muted ? 'bg-amber-500/20 text-amber-300' : 'text-fg-muted hover:text-fg hover:bg-panel'}`}
      >
        {call.muted ? <MicOff size={16} /> : <Mic size={16} />}
      </button>
      <button type="button" onClick={onHangUp} aria-label="Chiudi la chiamata" title="Chiudi la chiamata" className={`p-2 rounded-lg transition cursor-pointer ${STATUS_BUTTON.danger}`}>
        <PhoneOff size={16} />
      </button>
    </div>
  );
};
