import { useCallback, useEffect, useRef, useState } from 'react';
import { transcribe, warmVoice, type DictationTarget } from '../api/voice';
import { toSpeechWav } from '../utils/audio';

export type DictationState = 'idle' | 'recording' | 'transcribing';

interface DictationOptions extends DictationTarget {
  maxSeconds: number;
  onText: (text: string) => void;
  onError: (message: string) => void;
}

/** Il browser concede il microfono solo a una pagina HTTPS (o a localhost). */
export const canRecord = () => typeof MediaRecorder !== 'undefined' && !!navigator.mediaDevices?.getUserMedia;

export const micError = (err: unknown) => {
  const name = err instanceof DOMException ? err.name : '';
  if (name === 'NotAllowedError') return 'Il microfono è bloccato per questo sito: consentilo dalle impostazioni del browser.';
  if (name === 'NotFoundError') return 'Nessun microfono trovato.';
  return 'Non riesco a usare il microfono.';
};

/** Dettatura: registra dal microfono (o prende un file audio) e restituisce il testo. L'audio non resta da nessuna parte. */
export function useDictation({ maxSeconds, threadId, provider, model, onText, onError }: DictationOptions) {
  const [state, setState] = useState<DictationState>('idle');
  const [seconds, setSeconds] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const cancelled = useRef(false);
  const busy = useRef(false);
  const alive = useRef(true);

  const transcribeAudio = useCallback(
    async (audio: Blob) => {
      setState('transcribing');
      try {
        const text = await transcribe(await toSpeechWav(audio, maxSeconds), { threadId, provider, model });
        if (alive.current) onText(text);
      } catch (err) {
        if (alive.current) onError(err instanceof Error ? err.message : 'Trascrizione non riuscita.');
      } finally {
        busy.current = false;
        if (alive.current) setState('idle');
      }
    },
    [maxSeconds, threadId, provider, model, onText, onError],
  );

  const start = useCallback(async () => {
    if (busy.current) return;
    busy.current = true;
    cancelled.current = false;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (err) {
      busy.current = false;
      onError(micError(err));
      return;
    }
    const release = () => stream.getTracks().forEach((track) => track.stop());
    if (!alive.current) return release();
    void warmVoice();
    const chunks: Blob[] = [];
    const rec = new MediaRecorder(stream);
    recorder.current = rec;
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = () => {
      release();
      recorder.current = null;
      if (cancelled.current) {
        busy.current = false;
        if (alive.current) setState('idle');
      } else {
        void transcribeAudio(new Blob(chunks, { type: rec.mimeType }));
      }
    };
    rec.start();
    setSeconds(0);
    setState('recording');
  }, [onError, transcribeAudio]);

  const stop = useCallback(() => recorder.current?.stop(), []);
  const cancel = useCallback(() => {
    cancelled.current = true;
    recorder.current?.stop();
  }, []);

  const transcribeFile = useCallback(
    (file: Blob) => {
      if (busy.current) return;
      busy.current = true;
      void transcribeAudio(file);
    },
    [transcribeAudio],
  );

  useEffect(() => {
    if (state !== 'recording') return;
    const started = Date.now();
    const timer = setInterval(() => {
      const elapsed = Math.floor((Date.now() - started) / 1000);
      setSeconds(elapsed);
      // Un secondo prima del limite: ciò che si è detto si trascrive invece di essere rifiutato
      if (elapsed >= maxSeconds - 1) recorder.current?.stop();
    }, 250);
    return () => clearInterval(timer);
  }, [state, maxSeconds]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      cancelled.current = true;
      recorder.current?.stop();
    };
  }, []);

  return { state, seconds, start, stop, cancel, transcribeFile };
}
