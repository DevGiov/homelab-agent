import React, { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { AlertTriangle, Image as ImageIcon, Loader2, Mic, Paperclip, Pause, Phone, Play, Send, Square, WandSparkles, X } from 'lucide-react';
import type { Brief } from '../../api/brief';
import type { ImageAttachments } from '../../hooks/useImageAttachments';
import type { DictationTarget } from '../../api/voice';
import { canRecord, useDictation } from '../../hooks/useDictation';
import { isAudioFile } from '../../utils/audio';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { clock } from '../../utils/clock';

interface ChatComposerProps {
  attachments: ImageAttachments;
  isLoading: boolean;
  /** Un turno di un'altra conversazione è in corso: scrivere qui è bloccato finché non finisce. */
  isBusyElsewhere?: boolean;
  /** Perché ora non si invia (il testo resta nel campo). */
  blocked?: string;
  isPaused: boolean;
  /** Modello scelto che probabilmente non supporta le immagini allegate, se c'è. */
  textOnlyModel: string | null;
  /** `false` = l'invio non è partito (es. «Annulla» sulla conferma del cambio di modello): il testo resta nel campo. */
  onSend: (text: string) => boolean | void | Promise<boolean | void>;
  onStop?: () => void;
  onPause?: () => void;
  onResume?: () => void;
  onOpenImage: (url: string) => void;
  /**
   * Un comando con la barra (`/compact`, `/note …`): `false` se il testo è un messaggio. Con `true` il campo si svuota;
   * con una promessa si svuota quando risolve `true`.
   */
  onCommand?: (text: string) => boolean | Promise<boolean>;
  /** Riscrive il testo in una richiesta completa; null = non riuscita (lo dice la chat) e il testo resta com'era. */
  onImprove?: (text: string) => Promise<Brief | null>;
  /** Dettatura: il testo finisce nel campo, da controllare e inviare. Assente = il server non trascrive. */
  dictation?: DictationTarget & { maxSeconds: number; onError: (message: string) => void; onStart?: () => void };
  /** Comincia una chiamata. Assente = non si può (manca la voce, o ce n'è già una). */
  onCall?: () => void;
}

const noop = () => {};

/** Oltre questa altezza il campo scorre. */
const MAX_INPUT_HEIGHT = 220;

/** Campo di input con anteprima delle immagini allegate e controlli di invio, pausa e stop. */
export const ChatComposer: React.FC<ChatComposerProps> = ({
  attachments,
  isLoading,
  isBusyElsewhere = false,
  blocked,
  isPaused,
  textOnlyModel,
  onSend,
  onStop,
  onPause,
  onResume,
  onOpenImage,
  onCommand,
  onImprove,
  dictation,
  onCall,
}) => {
  const [input, setInput] = useState('');
  const [improving, setImproving] = useState(false);
  /** Dopo «Migliora»: il testo di prima, per tornarci, o la domanda a cui rispondere. */
  const [improved, setImproved] = useState<{ original: string } | { question: string } | null>(null);
  const inputRef = useRef('');
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const pendingRef = useRef(false);
  /** I comandi partiti e non ancora finiti: un secondo Invio non li ripete. */
  const runningRef = useRef(new Set<string>());
  const audioInputRef = useRef<HTMLInputElement>(null);
  const { images, isProcessing } = attachments;
  const canSend = input.trim() !== '' || images.length > 0;

  // Il campo cresce con il testo: una richiesta riscritta si deve leggere intera prima di mandarla
  useLayoutEffect(() => {
    inputRef.current = input;
    const box = textareaRef.current;
    if (!box) return;
    box.style.height = 'auto';
    if (input && box.scrollHeight > 0) box.style.height = `${Math.min(box.scrollHeight, MAX_INPUT_HEIGHT)}px`;
  }, [input]);

  // Il dettato si aggiunge a ciò che c'è già: chi parla può completare una frase scritta
  const addDictated = useCallback((text: string) => {
    setInput((current) => (current.trim() ? `${current.trimEnd()} ${text}` : text));
    textareaRef.current?.focus();
  }, []);
  const voice = useDictation({ ...dictation, maxSeconds: dictation?.maxSeconds ?? 0, onText: addDictated, onError: dictation?.onError ?? noop });
  const isRecording = voice.state === 'recording';

  const toggleMic = () => {
    if (isRecording) return voice.stop();
    dictation?.onStart?.();
    // Senza HTTPS il browser non dà il microfono: resta la scelta di un file, che sul telefono apre il registratore
    if (!canRecord()) audioInputRef.current?.click();
    else void voice.start();
  };

  const addFiles = (files: FileList) => {
    const audio = dictation ? Array.from(files).find(isAudioFile) : undefined;
    if (audio) voice.transcribeFile(audio);
    else attachments.addFiles(files);
  };

  const improve = async () => {
    const text = input.trim();
    if (!onImprove || !text || improving) return;
    setImproving(true);
    setImproved(null);
    try {
      const brief = await onImprove(text);
      // Chi ha continuato a scrivere (o ha già inviato) tiene il suo testo
      if (!brief || inputRef.current.trim() !== text) return;
      if (brief.question) {
        setImproved({ question: brief.question });
      } else {
        setInput(brief.prompt);
        setImproved({ original: text });
      }
      textareaRef.current?.focus();
    } finally {
      setImproving(false);
    }
  };

  const submit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!canSend || isBusyElsewhere || blocked) return;
    // Il campo si svuota alla partenza dell'invio, non prima: se chi manda dice di no, chi scrive non perde il testo.
    // Un secondo invio mentre il primo aspetta una conferma non parte.
    if (pendingRef.current) return;
    const text = input.trim();
    if (runningRef.current.has(text)) return;
    // Un comando (`/compact`) lo esegue la chat: non diventa un messaggio, e il campo si svuota
    const command = images.length === 0 ? (onCommand?.(text) ?? false) : false;
    if (command !== false) {
      if (command !== true) {
        runningRef.current.add(text);
        const done = await command;
        runningRef.current.delete(text);
        // Non riuscito, o nel frattempo si è scritto altro: ciò che c'è nel campo resta
        if (!done || inputRef.current.trim() !== text) return;
      }
      setInput('');
      setImproved(null);
      if (textareaRef.current) textareaRef.current.style.height = 'auto';
      return;
    }
    pendingRef.current = true;
    try {
      const sent = onSend(text);
      // Un invio sincrono svuota subito il campo (come prima); uno che aspetta una conferma lo svuota dopo
      if (sent instanceof Promise ? (await sent) === false : sent === false) return;
    } finally {
      pendingRef.current = false;
    }
    setInput((current) => (current.trim() === text ? '' : current));
    setImproved(null);
    if (textareaRef.current) textareaRef.current.style.height = 'auto';
  };

  const openFilePicker = () => fileInputRef.current?.click();

  // Brevi: a 16 px (schermi piccoli) un testo più lungo va a capo e la casella di una riga lo taglia
  const placeholder = blocked
    ? blocked
    : isBusyElsewhere
    ? "Un'altra conversazione sta lavorando..."
    : isLoading
    ? isPaused
      ? 'In pausa: scrivi per mettere in coda...'
      : 'Scrivi: andrà in coda...'
    : images.length > 0
    ? "Istruzioni per l'immagine (facoltative)..."
    : 'Scrivi un messaggio...';

  const micButton = dictation && !isBusyElsewhere && (
    <button
      type="button"
      onClick={toggleMic}
      disabled={voice.state === 'transcribing'}
      className={`p-1.5 sm:p-2 rounded-lg transition cursor-pointer disabled:opacity-40 disabled:cursor-default ${
        isRecording ? STATUS_BUTTON.danger : 'text-fg-muted hover:text-accent-text hover:bg-panel'
      }`}
      title={isRecording ? 'Ferma e trascrivi' : 'Detta il messaggio'}
      aria-label={isRecording ? 'Ferma e trascrivi' : 'Detta il messaggio'}
    >
      {isRecording ? <Square size={14} className="fill-current" /> : <Mic size={15} />}
    </button>
  );

  return (
    <>
      {images.length > 0 && textOnlyModel && (
        <div className="max-w-4xl mx-auto w-full px-1 text-xs text-amber-400 flex items-center gap-1.5">
          <AlertTriangle size={12} className="shrink-0" />
          <span>
            Il modello selezionato (<strong>{textOnlyModel}</strong>) potrebbe non supportare la visione. Scegli un modello che
            accetta immagini.
          </span>
        </div>
      )}

      {images.length > 0 && (
        <div className="max-w-4xl mx-auto w-full flex items-center gap-2 overflow-x-auto py-1 px-1">
          {images.map((img) => (
            <div
              key={img.id}
              className="relative group shrink-0 rounded-xl overflow-hidden border border-border bg-panel shadow-md flex items-center"
            >
              <img
                src={img.dataUrl}
                alt={img.name}
                className="h-14 w-14 sm:h-16 sm:w-16 object-cover cursor-pointer hover:opacity-90 transition"
                onClick={() => onOpenImage(img.dataUrl)}
                title="Clicca per ingrandire"
              />
              <button
                type="button"
                onClick={() => attachments.remove(img.id)}
                className="absolute top-1 right-1 p-0.5 rounded-full bg-black/70 text-white/90 hover:text-white hover:bg-rose-600 transition shadow-sm cursor-pointer"
                title="Rimuovi immagine"
                aria-label={`Rimuovi l'immagine ${img.name}`}
              >
                <X size={12} />
              </button>
              <div className="absolute bottom-0 inset-x-0 bg-black/60 px-1 py-0.5 text-xs text-white truncate max-w-[56px] sm:max-w-[64px]">
                {img.name}
              </div>
            </div>
          ))}
          {isProcessing && (
            <div className="h-14 sm:h-16 px-3 rounded-xl border border-dashed border-accent/40 bg-accent/10 flex items-center gap-2 text-accent-text text-xs shrink-0 animate-tint-pulse">
              <Loader2 size={16} className="animate-spin" />
              <span>Ottimizzazione...</span>
            </div>
          )}
          <button
            type="button"
            onClick={openFilePicker}
            className="h-14 w-14 sm:h-16 sm:w-16 rounded-xl border border-dashed border-border hover:border-accent flex flex-col items-center justify-center text-fg-muted hover:text-accent-text transition shrink-0 bg-panel/40 cursor-pointer"
            title="Aggiungi altra immagine"
            aria-label="Allega un'altra immagine"
          >
            <Paperclip size={16} />
            <span className="text-xs mt-1">+ Altro</span>
          </button>
        </div>
      )}

      {isProcessing && images.length === 0 && (
        <div className="max-w-4xl mx-auto w-full mb-2 flex items-center gap-2 text-xs text-accent-text px-2">
          <Loader2 size={14} className="animate-spin" />
          <span>Elaborazione e ottimizzazione foto in corso...</span>
        </div>
      )}

      <input
        ref={fileInputRef}
        type="file"
        accept={`image/jpeg,image/png,image/webp,image/gif,image/heic,image/heif,.heic,.heif,image/*${dictation ? ',audio/*' : ''}`}
        multiple
        onChange={(e) => {
          if (e.target.files?.length) {
            addFiles(e.target.files);
            e.target.value = '';
          }
        }}
        className="hidden"
      />
      {dictation && (
        <input
          ref={audioInputRef}
          type="file"
          accept="audio/*"
          capture
          onChange={(e) => {
            if (e.target.files?.length) voice.transcribeFile(e.target.files[0]);
            e.target.value = '';
          }}
          className="hidden"
          aria-label="Registra o scegli un audio"
        />
      )}

      {voice.state !== 'idle' && (
        <div role="status" className="max-w-4xl mx-auto w-full mb-1.5 px-1 flex items-center gap-2 text-xs text-fg-muted">
          {isRecording ? (
            <>
              <span className="w-2 h-2 rounded-full bg-rose-500 animate-pulse shrink-0" aria-hidden="true" />
              <span className="text-fg">Ti ascolto</span>
              <span className="tabular-nums" aria-hidden="true">
                {clock(voice.seconds)}
              </span>
              <button type="button" onClick={voice.cancel} className="text-accent-text hover:underline cursor-pointer">
                Annulla
              </button>
            </>
          ) : (
            <>
              <Loader2 size={12} className="animate-spin shrink-0" aria-hidden="true" />
              <span>Trascrivo...</span>
            </>
          )}
        </div>
      )}

      {improved && (
        <div role="status" className="max-w-4xl mx-auto w-full mb-1.5 px-1 flex items-center gap-2 text-xs text-fg-muted">
          <WandSparkles size={12} className="shrink-0 text-accent-text" aria-hidden="true" />
          {'question' in improved ? (
            <span className="text-fg">Manca un dato: {improved.question}</span>
          ) : (
            <>
              <span>Richiesta riscritta: controllala prima di inviarla.</span>
              <button
                type="button"
                onClick={() => {
                  setInput(improved.original);
                  setImproved(null);
                  textareaRef.current?.focus();
                }}
                className="text-accent-text hover:underline cursor-pointer"
              >
                Torna al mio testo
              </button>
            </>
          )}
        </div>
      )}

      <form onSubmit={submit} className="max-w-4xl mx-auto w-full relative flex items-center">
        <button
          type="button"
          onClick={openFilePicker}
          disabled={isBusyElsewhere}
          className="absolute left-2 sm:left-2.5 p-1.5 text-fg-muted hover:text-accent-text hover:bg-panel rounded-lg transition cursor-pointer z-10 disabled:opacity-40"
          title="Allega immagine (o trascina/incolla con Ctrl+V)"
          aria-label="Allega immagine"
        >
          <ImageIcon size={17} />
        </button>
        <textarea
          ref={textareaRef}
          rows={1}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder={placeholder}
          aria-label="Messaggio"
          disabled={isBusyElsewhere}
          className={`w-full bg-input-bg border border-input-border rounded-xl pl-9 sm:pl-10 ${(isLoading && canSend) || dictation ? 'pr-28' : 'pr-20'} py-2.5 sm:py-3 text-xs sm:text-sm text-fg focus:border-accent resize-none transition`}
        />
        {isLoading ? (
          <div className="absolute right-1.5 sm:right-2 flex items-center gap-1">
            {!canSend && micButton}
            {canSend && !isBusyElsewhere && (
              <button
                type="submit"
                className="p-1.5 sm:p-2 bg-accent hover:bg-accent-hover text-accent-contrast rounded-lg transition active:scale-95 shadow-md shadow-accent/25 cursor-pointer"
                title="Metti in coda: parte quando finisce il turno in corso"
                aria-label="Invia"
              >
                <Send size={14} />
              </button>
            )}
            <button
              type="button"
              onClick={isPaused ? onResume : onPause}
              className={`p-1.5 sm:p-2 rounded-lg transition active:scale-95 shadow-md cursor-pointer ${
                isPaused
                  ? 'bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 shadow-amber-500/20'
                  : 'glass-card border border-border text-fg-muted hover:text-fg hover:border-accent/40'
              }`}
              title={isPaused ? 'Riprendi esecuzione' : 'Metti in pausa'}
              aria-label={isPaused ? 'Riprendi' : 'Pausa'}
              aria-pressed={isPaused}
            >
              {isPaused ? <Play size={14} className="fill-current text-amber-400" /> : <Pause size={14} />}
            </button>
            <button
              type="button"
              onClick={onStop}
              className={`p-1.5 sm:p-2 ${STATUS_BUTTON.danger} rounded-lg transition active:scale-95 shadow-md shadow-rose-600/30 cursor-pointer`}
              title="Interrompi esecuzione"
              aria-label="Interrompi"
            >
              <Square size={14} className="fill-current" />
            </button>
          </div>
        ) : (
          <div className="absolute right-1.5 sm:right-2 flex items-center gap-1">
          {onImprove && input.trim() !== '' && !isBusyElsewhere && (
            <button
              type="button"
              onClick={improve}
              disabled={improving}
              className="p-1.5 sm:p-2 text-fg-muted hover:text-accent-text hover:bg-panel rounded-lg transition cursor-pointer disabled:cursor-default"
              title="Migliora la richiesta: la riscrive in modo completo, poi la controlli e la invii tu"
              aria-label="Migliora la richiesta"
              aria-busy={improving}
            >
              {improving ? <Loader2 size={15} className="animate-spin" /> : <WandSparkles size={15} />}
            </button>
          )}
          {/* Con del testo nel campo il posto è di «Migliora» */}
          {onCall && !canSend && !isBusyElsewhere && voice.state === 'idle' && (
            <button
              type="button"
              onClick={onCall}
              className="p-1.5 sm:p-2 text-fg-muted hover:text-accent-text hover:bg-panel rounded-lg transition cursor-pointer"
              title="Chiama: parla con l'agente a voce"
              aria-label="Chiama"
            >
              <Phone size={15} />
            </button>
          )}
          {micButton}
          <button
            type="submit"
            disabled={!canSend || Boolean(blocked)}
            className="p-1.5 sm:p-2 bg-accent hover:bg-accent-hover disabled:opacity-40 disabled:hover:bg-accent text-accent-contrast rounded-lg transition active:scale-95 shadow-md shadow-accent/25 cursor-pointer"
            title={images.length > 0 && !input.trim() ? "Invia immagine per l'analisi automatica" : 'Invia messaggio'}
            aria-label="Invia"
          >
            <Send size={15} />
          </button>
          </div>
        )}
      </form>
    </>
  );
};
