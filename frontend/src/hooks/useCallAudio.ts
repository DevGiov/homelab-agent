import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { audioRoute, diagnosticText, listAudioDevices, NO_DEVICES, type AudioDevice, type AudioDevices, type AudioRoute } from '../utils/audioRoute';
import { CallSpeaker, type Microphone } from '../utils/callAudio';
import { micError } from './useDictation';

/** Ciò che l'utente ha scelto l'ultima volta. Un dispositivo che non c'è più si ignora. */
const STORAGE_KEY = 'call_audio';

interface Choice {
  input: string;
  output: string;
  /** Su iPhone: passare dall'elemento `<audio>`, o no. `null` = da solo, quando il browser elenca delle uscite. */
  speakerTest: boolean | null;
}

function readChoice(): Choice {
  const none = { input: '', output: '', speakerTest: null };
  try {
    return { ...none, ...JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}') };
  } catch {
    return none;
  }
}

function saveChoice(change: Partial<Choice>) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...readChoice(), ...change }));
  } catch {
    // localStorage non disponibile: la scelta vale per questa chiamata
  }
}

/** Ciò che la barra della chiamata mostra e fa per l'audio. */
export interface CallAudio {
  inputs: AudioDevice[];
  /** Vuoto se qui l'uscita non si sceglie. */
  outputs: AudioDevice[];
  /** '' = predefinito. */
  input: string;
  output: string;
  /** La riga al posto dell'elenco delle uscite. */
  outputHint: string;
  /** `null` = la prova non si offre; altrimenti se è in uso. */
  speakerTest: boolean | null;
  error: string;
  /** Il testo da copiare: si compone quando serve. */
  diagnostics: () => string;
  selectInput: (id: string) => void;
  selectOutput: (id: string) => void;
  setSpeakerTest: (on: boolean) => void;
}

interface Session {
  route: AudioRoute;
  speaker: CallSpeaker;
  microphone: Microphone | null;
  output: string;
}

interface View {
  route: AudioRoute;
  devices: AudioDevices;
  input: string;
  output: string;
  path: 'direct' | 'element';
  outputRate?: number;
  microphoneRate?: number;
  error: string;
  lastError: string;
}

const EMPTY: View = { route: { platform: 'other', method: 'none' }, devices: NO_DEVICES, input: '', output: '', path: 'direct', error: '', lastError: '' };

const refused = (err: unknown) =>
  (err as { name?: string } | null)?.name === 'NotAllowedError' ? 'Tocca di nuovo per cambiare uscita.' : 'Non riesco a cambiare uscita.';

/** Il microfono e l'uscita di una chiamata. */
export function useCallAudio() {
  const [view, setView] = useState<View>(EMPTY);
  const session = useRef<Session | null>(null);
  // Resta tra una chiamata e l'altra: al tocco successivo si sa già che cosa c'è
  const devices = useRef<AudioDevices>(NO_DEVICES);
  const listing = useRef(0);

  const change = useCallback((next: Partial<View>) => setView((v) => ({ ...v, ...next })), []);

  /** `message` è ciò che il pannello dice; senza, l'errore resta solo nei dettagli. */
  const failed = useCallback(
    (err: unknown, message = '') => {
      const { name, message: detail } = (err ?? {}) as { name?: string; message?: string };
      change({ lastError: `${name ?? 'Errore'}: ${detail ?? String(err)}`, path: session.current?.speaker.path ?? 'direct', ...(message && { error: message }) });
    },
    [change],
  );

  /** Senza attese prima di `setOutput`: su iPhone deve partire dal tocco. */
  const pick = useCallback(
    (current: Session, id: string, remember: boolean) => {
      const done = current.speaker.setOutput(id);
      change({ path: current.speaker.path, error: '' });
      done.then(
        () => {
          if (session.current !== current) return;
          current.output = id;
          if (remember) saveChoice({ output: id });
          change({ output: id });
        },
        (err: unknown) => {
          if (session.current !== current) return;
          failed(err, refused(err));
        },
      );
    },
    [change, failed],
  );

  const refresh = useCallback(async () => {
    const mine = ++listing.current;
    let found: AudioDevices;
    try {
      found = await listAudioDevices();
    } catch (err) {
      failed(err);
      return devices.current;
    }
    if (mine !== listing.current) return devices.current;
    devices.current = found;
    change({ devices: found });
    const current = session.current;
    if (current?.output && !found.outputs.some((d) => d.id === current.output)) {
      current.output = '';
      change({ output: '' });
      // Su iPhone qui non c'è un tocco: si torna all'uscita del contesto, che il sistema sposta da sé
      if (current.route.platform === 'ios') current.speaker.useDirect();
      else current.speaker.setOutput('').catch((err: unknown) => failed(err));
      change({ path: current.speaker.path });
    }
    return found;
  }, [change, failed]);

  useEffect(() => {
    const media = navigator.mediaDevices;
    const onChange = () => void refresh();
    media?.addEventListener?.('devicechange', onChange);
    return () => media?.removeEventListener?.('devicechange', onChange);
  }, [refresh]);

  /** Dentro il tocco che avvia la chiamata: la voce, e il microfono da chiedere. */
  const open = useCallback(() => {
    const route = audioRoute();
    const saved = readChoice();
    const speaker = new CallSpeaker(route.method, (err, inUse) => failed(err, inUse ? refused(err) : ''));
    const current: Session = { route, speaker, microphone: null, output: '' };
    session.current = current;
    setView({ ...EMPTY, route, devices: devices.current });
    const known = route.method === 'element' ? devices.current.outputs : [];
    if (route.platform === 'ios') {
      if (saved.speakerTest ?? known.length > 0) speaker.useElement();
      else speaker.prepareElement(); // non si sa ancora se serve: intanto parte dal tocco
      if (saved.speakerTest !== false && known.some((d) => d.id === saved.output) && navigator.userActivation?.isActive !== false) pick(current, saved.output, false);
    } else if (route.method === 'element') speaker.useElement();
    change({ path: speaker.path, outputRate: speaker.sampleRate });
    return { speaker, input: saved.input };
  }, [change, failed, pick]);

  /** Il microfono è aperto: ora i dispositivi hanno un nome. */
  const attach = useCallback(
    (microphone: Microphone) => {
      const current = session.current;
      if (!current) return;
      current.microphone = microphone;
      change({ input: microphone.deviceId, microphoneRate: microphone.sampleRate });
      void refresh().then((found) => {
        if (session.current !== current) return;
        const { platform, method } = current.route;
        const saved = readChoice();
        if (platform === 'ios') {
          if (saved.speakerTest ?? (method === 'element' && found.outputs.length > 0)) current.speaker.useElement();
          else current.speaker.useDirect();
          change({ path: current.speaker.path });
        } else if (method !== 'none' && !current.output && found.outputs.some((d) => d.id === saved.output)) {
          pick(current, saved.output, false);
        }
      });
    },
    [change, pick, refresh],
  );

  const inputLost = useCallback(() => change({ input: session.current?.microphone?.deviceId ?? '' }), [change]);

  const close = useCallback(() => {
    session.current = null;
    setView(EMPTY);
  }, []);

  const selectInput = useCallback(
    (id: string) => {
      const current = session.current;
      const microphone = current?.microphone;
      if (!current || !microphone) return;
      change({ error: '' });
      microphone.setInput(id).then(
        () => {
          if (session.current !== current) return;
          saveChoice({ input: microphone.deviceId });
          change({ input: microphone.deviceId, microphoneRate: microphone.sampleRate });
          void refresh();
        },
        (err: unknown) => {
          if (session.current === current) failed(err, `${micError(err)} Resta quello di prima.`);
        },
      );
    },
    [change, failed, refresh],
  );

  const selectOutput = useCallback(
    (id: string) => {
      if (session.current) pick(session.current, id, true);
    },
    [pick],
  );

  const setSpeakerTest = useCallback(
    (on: boolean) => {
      const current = session.current;
      if (!current) return;
      saveChoice({ speakerTest: on });
      if (on) current.speaker.useElement();
      else {
        current.speaker.useDirect();
        current.output = '';
        change({ output: '' });
      }
      change({ path: current.speaker.path, error: '' });
    },
    [change],
  );

  const audio = useMemo<CallAudio>(() => {
    const { route, devices: found, input, output, path, outputRate, microphoneRate, lastError } = view;
    return {
      inputs: found.inputs,
      outputs: route.method === 'none' ? [] : found.outputs,
      input,
      output,
      outputHint:
        route.platform === 'android'
          ? 'Su Android la scelta del microfono cambia anche l\'uscita.'
          : 'Per cambiare uscita usa il Centro di Controllo, oppure collega cuffie o una cassa.',
      // Sempre, su iPhone: se il percorso scelto da solo va male, si deve poter tornare all'altro
      speakerTest: route.platform === 'ios' ? path === 'element' : null,
      error: view.error,
      diagnostics: () => diagnosticText({ ...route, path, devices: found, input, output, outputRate, microphoneRate, lastError }),
      selectInput,
      selectOutput,
      setSpeakerTest,
    };
  }, [view, selectInput, selectOutput, setSpeakerTest]);

  return { audio, open, attach, inputLost, close };
}
