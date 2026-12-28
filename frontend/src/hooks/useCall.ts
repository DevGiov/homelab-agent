import { useCallback, useEffect, useRef, useState } from 'react';
import { openCallSocket, type CallEvent, type CallRequest } from '../api/voice';
import { openMicrophone, type CallSpeaker, type Microphone } from '../utils/callAudio';
import { useCallAudio } from './useCallAudio';
import { canRecord, micError } from './useDictation';

/** `connecting` lo decide il browser; gli altri li dice il server (backend: app/channels/call.py). */
export type CallState = 'connecting' | 'preparing' | 'listening' | 'hearing' | 'thinking' | 'speaking';

export interface ActiveCall {
  state: CallState;
  /** Le ultime parole capite, o sentite e lasciate cadere (`ignored`). */
  heard: string;
  /** Le parole sentite, se il controllo le ha corrette. */
  original?: string;
  ignored: boolean;
  muted: boolean;
  startedAt: number;
  /** Le frasi di questa chiamata si conservano per un giorno: l'utente deve saperlo. */
  keepsAudio: boolean;
}

interface CallCallbacks {
  /** È partito il turno di una frase: la conversazione (nuova, se la chiamata è cominciata senza) la mostra. */
  onTurn: (threadId: string, words: string) => void;
  onError: (message: string) => void;
}

interface Running {
  socket: WebSocket | null;
  microphone: Microphone | null;
  speaker: CallSpeaker;
  threadId: string | null;
  wakeLock: WakeLockSentinel | null;
  muted: boolean;
}

/** Una chiamata con l'agente: il microfono resta aperto, il server decide quando una frase è finita e quando rispondere. */
export function useCall({ onTurn, onError }: CallCallbacks) {
  const [call, setCall] = useState<ActiveCall | null>(null);
  const running = useRef<Running | null>(null);
  const callbacks = useRef({ onTurn, onError });
  callbacks.current = { onTurn, onError };
  const { audio, open: openAudio, attach, inputLost, close: closeAudio } = useCallAudio();

  const hangUp = useCallback(() => {
    const run = running.current;
    running.current = null;
    setCall(null);
    if (!run) return;
    closeAudio();
    run.microphone?.stop();
    run.speaker.close();
    run.wakeLock?.release().catch(() => {});
    if (run.socket?.readyState === WebSocket.OPEN) run.socket.send(JSON.stringify({ type: 'end' }));
    run.socket?.close();
  }, [closeAudio]);

  const start = useCallback(
    async (request: CallRequest) => {
      if (running.current) return;
      if (!canRecord()) {
        callbacks.current.onError('Il browser dà il microfono solo a una pagina HTTPS: apri l\'app da un indirizzo https.');
        return;
      }
      // Prima di ogni attesa: la voce parte dal tocco
      const { speaker, input } = openAudio();
      const run: Running = { socket: null, microphone: null, speaker, threadId: request.threadId, wakeLock: null, muted: false };
      running.current = run;
      const active = () => running.current === run;
      const change = (next: Partial<ActiveCall>) => active() && setCall((c) => c && { ...c, ...next });
      const fail = (message: string) => {
        if (!active()) return;
        hangUp();
        callbacks.current.onError(message);
      };
      setCall({ state: 'connecting', heard: '', ignored: false, muted: false, startedAt: Date.now(), keepsAudio: false });

      let microphone: Microphone;
      try {
        microphone = await openMicrophone(
          (pcm) => {
            if (run.socket?.readyState === WebSocket.OPEN) run.socket.send(pcm);
          },
          (recovered) => {
            if (!recovered) return fail('Il microfono si è scollegato: la chiamata è finita.');
            if (!active()) return;
            inputLost();
            callbacks.current.onError('Il microfono si è scollegato: ora uso quello predefinito.');
          },
          input,
        );
      } catch (err) {
        fail(micError(err));
        return;
      }
      if (!active()) return microphone.stop();
      run.microphone = microphone;
      microphone.setMuted(run.muted); // può averlo spento mentre si apriva
      attach(microphone);
      // Su un telefono lo schermo che si spegne chiude il microfono. Il browser lascia il blocco quando si passa a un'altra app
      const stayAwake = () => {
        if (!active()) return document.removeEventListener('visibilitychange', stayAwake);
        if (document.visibilityState === 'visible')
          navigator.wakeLock?.request('screen').then((lock) => (active() ? (run.wakeLock = lock) : void lock.release()), () => {});
      };
      document.addEventListener('visibilitychange', stayAwake);
      stayAwake();

      let rate = 0;
      let words = '';
      const onEvent = (event: CallEvent) => {
        switch (event.type) {
          case 'ready':
            return change({ keepsAudio: event.keeps_audio });
          case 'state':
            return change({ state: event.state });
          case 'heard':
            words = event.text;
            return change({ heard: event.text, original: event.original, ignored: false });
          case 'ignored':
            return change({ heard: event.text, original: undefined, ignored: true });
          case 'turn':
            run.threadId = event.thread_id;
            return callbacks.current.onTurn(event.thread_id, words);
          case 'audio':
            rate = event.rate;
            return;
          case 'hold':
            return run.speaker.hold();
          case 'resume':
            return run.speaker.resume();
          case 'clear':
            return run.speaker.clear();
          case 'notice':
            return callbacks.current.onError(event.message);
          case 'error':
            return fail(event.message);
          case 'ended':
            return event.reason ? fail(event.reason) : hangUp();
        }
      };
      const socket = await openCallSocket(request);
      if (!active()) return socket.close();
      run.socket = socket;
      socket.onmessage = (e: MessageEvent<string | ArrayBuffer>) => {
        if (!active()) return;
        if (typeof e.data === 'string') onEvent(JSON.parse(e.data));
        else run.speaker.play(e.data, rate);
      };
      socket.onclose = () => fail('La chiamata è caduta: controlla la rete e riprova.');
    },
    [hangUp, openAudio, attach, inputLost],
  );

  const toggleMute = useCallback(() => {
    const run = running.current;
    if (!run) return;
    run.muted = !run.muted;
    run.microphone?.setMuted(run.muted);
    setCall((c) => c && { ...c, muted: run.muted });
  }, []);

  /** La conversazione aperta è un'altra: la chiamata, che resta su quella di prima, si chiude. */
  const leaveThread = useCallback(
    (threadId: string | null) => {
      if (running.current && running.current.threadId !== threadId) hangUp();
    },
    [hangUp],
  );

  useEffect(() => hangUp, [hangUp]);

  return { call: call && { ...call, audio }, start, hangUp, toggleMute, leaveThread };
}
