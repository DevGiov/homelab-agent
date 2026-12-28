import React, { useEffect, useId, useState } from 'react';
import { Mic, MicOff, PhoneOff } from 'lucide-react';
import type { ActiveCall, CallState } from '../../hooks/useCall';
import type { CallAudio } from '../../hooks/useCallAudio';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { clock } from '../../utils/clock';
import { CallAudioPanel } from './CallAudioPanel';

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

const BUTTON = 'min-w-10 min-h-10 shrink-0 inline-flex items-center justify-center rounded-lg transition cursor-pointer';

/** La chiamata in corso, sopra il campo: a chi tocca, le ultime parole capite, l'audio, il microfono e la chiusura. */
export const CallBar: React.FC<{ call: ActiveCall & { audio: CallAudio }; onToggleMute: () => void; onHangUp: () => void }> = ({ call, onToggleMute, onHangUp }) => {
  const [open, setOpen] = useState(false);
  const panel = useId();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const mute = call.muted ? 'Riattiva il microfono' : 'Silenzia il microfono';

  return (
    <div role="group" aria-label="Chiamata in corso" className="max-w-4xl mx-auto w-full rounded-xl border border-accent/40 bg-accent/10">
      <div className="flex items-center gap-2 sm:gap-3 px-3 py-2">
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
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={open ? panel : undefined}
          className={`${BUTTON} px-2 text-xs font-medium ${open ? 'bg-panel text-fg' : 'text-fg-muted hover:text-fg hover:bg-panel'}`}
        >
          Audio
        </button>
        <button
          type="button"
          onClick={onToggleMute}
          aria-pressed={call.muted}
          aria-label={mute}
          title={mute}
          className={`${BUTTON} ${call.muted ? 'bg-amber-500/20 text-amber-300' : 'text-fg-muted hover:text-fg hover:bg-panel'}`}
        >
          {call.muted ? <MicOff size={16} /> : <Mic size={16} />}
        </button>
        <button type="button" onClick={onHangUp} aria-label="Chiudi la chiamata" title="Chiudi la chiamata" className={`${BUTTON} ${STATUS_BUTTON.danger}`}>
          <PhoneOff size={16} />
        </button>
      </div>
      {open && <CallAudioPanel id={panel} audio={call.audio} />}
    </div>
  );
};
