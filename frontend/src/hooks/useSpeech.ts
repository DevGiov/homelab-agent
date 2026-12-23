import { useCallback, useEffect, useRef, useState } from 'react';
import { openSpeech } from '../api/voice';
import { pcmReader } from '../utils/audio';

export interface Speaking {
  id: string;
  /** `loading` finché non si sente la prima parola. */
  state: 'loading' | 'playing';
}

/** Lettura ad alta voce di un messaggio alla volta: l'audio suona mentre il server sintetizza le frasi dopo. */
export function useSpeech(onError: (message: string) => void) {
  const [speaking, setSpeaking] = useState<Speaking | null>(null);
  const current = useRef<{ abort: AbortController; audio: AudioContext } | null>(null);

  const stop = useCallback(() => {
    const running = current.current;
    current.current = null;
    setSpeaking(null);
    if (!running) return;
    running.abort.abort();
    void running.audio.close();
  }, []);

  const speak = useCallback(
    async (id: string, text: string, sensitivity?: string) => {
      stop();
      // Creato dentro il clic: il browser fa suonare solo un audio chiesto dall'utente
      const run = { abort: new AbortController(), audio: new AudioContext() };
      current.current = run;
      const active = () => current.current === run;
      setSpeaking({ id, state: 'loading' });
      try {
        const { body, sampleRate } = await openSpeech(text, sensitivity, run.abort.signal);
        const reader = body.getReader();
        const samplesOf = pcmReader();
        let at = 0;
        while (active()) {
          const { done, value } = await reader.read();
          if (done || !active()) break;
          const samples = samplesOf(value);
          if (samples.length === 0) continue;
          const buffer = run.audio.createBuffer(1, samples.length, sampleRate);
          buffer.copyToChannel(samples, 0);
          const source = run.audio.createBufferSource();
          source.buffer = buffer;
          source.connect(run.audio.destination);
          at = Math.max(at, run.audio.currentTime + 0.05);
          source.start(at);
          at += buffer.duration;
          setSpeaking((s) => (s?.state === 'loading' ? { id, state: 'playing' } : s));
        }
        if (!active()) return;
        await new Promise((resolve) => setTimeout(resolve, Math.max(0, at - run.audio.currentTime) * 1000));
        if (active()) stop();
      } catch (err) {
        if (!active()) return; // fermata dall'utente
        stop();
        onError(err instanceof Error && err.name === 'ApiError' ? err.message : 'La lettura si è interrotta.');
      }
    },
    [onError, stop],
  );

  useEffect(() => stop, [stop]);

  return { speaking, speak, stop };
}
