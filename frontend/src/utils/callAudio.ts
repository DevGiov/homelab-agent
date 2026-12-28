// L'audio di una chiamata: il microfono a pezzi verso il server, e la voce dell'agente che si può sospendere e buttare.
import workletUrl from './micWorklet.js?url&no-inline';
import { pcmReader } from './audio';
import type { OutputMethod } from './audioRoute';

export interface Microphone {
  setMuted: (muted: boolean) => void;
  /** Cambia microfono senza fermare la chiamata; se quello nuovo non si apre, resta quello di prima e l'errore esce. */
  setInput: (deviceId: string) => Promise<void>;
  stop: () => void;
  /** Quello in uso, tra quelli scelti; '' = il predefinito. */
  readonly deviceId: string;
  readonly sampleRate: number;
}

/** Una telefonata in arrivo o lo schermo spento sospendono l'audio della pagina: quando si può, riparte. Restituisce come smettere. */
function keepRunning(audio: AudioContext, wanted = () => true): () => void {
  const wake = () => {
    if (wanted() && audio.state !== 'running' && audio.state !== 'closed' && document.visibilityState === 'visible') audio.resume().catch(() => {});
  };
  audio.addEventListener('statechange', wake);
  document.addEventListener('visibilitychange', wake);
  return () => {
    audio.removeEventListener('statechange', wake);
    document.removeEventListener('visibilitychange', wake);
  };
}

// Il browser toglie dal microfono la voce che esce dall'altoparlante: senza, l'agente interromperebbe sé stesso. Su iPhone
// spento, questo manderebbe anche la voce all'auricolare
const capture = (deviceId: string) =>
  navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, ...(deviceId && { deviceId: { exact: deviceId } }) },
  });

const release = (stream: MediaStream) => stream.getTracks().forEach((track) => track.stop()); // non fa partire `ended`: quello è solo del browser

/** Apre il microfono (lancia l'errore del browser se non si può) e ne manda i pezzi: PCM a 16 bit, mono, 16 kHz. `onLost`: è
 * stato staccato, o il permesso tolto; con `recovered` si è già passati al predefinito. Un `deviceId` che non c'è più vale
 * il predefinito. */
export async function openMicrophone(onChunk: (pcm: ArrayBuffer) => void, onLost: (recovered: boolean) => void, deviceId = ''): Promise<Microphone> {
  let current = deviceId;
  let stream = await capture(current).catch((err: unknown) => {
    if (!current || (err as { name?: string } | null)?.name === 'NotAllowedError') throw err;
    current = '';
    return capture(current);
  });
  const audio = new AudioContext();
  const letGo = keepRunning(audio);
  let source: MediaStreamAudioSourceNode | null = null;
  let node: AudioWorkletNode;
  let muted = false;
  let closed = false;
  // Le richieste di cambio: una risposta più vecchia di quella già usata si butta
  let asked = 0;
  let used = 0;
  let pending: Promise<unknown> = Promise.resolve();

  const stop = () => {
    closed = true;
    letGo();
    release(stream);
    void audio.close();
  };

  /** Il worklet resta lo stesso: cambia solo ciò che ci entra. */
  const connect = (next: MediaStream, id: string) => {
    const fresh = audio.createMediaStreamSource(next); // se lancia, quello di prima resta
    next.getAudioTracks().forEach((track) => (track.enabled = !muted));
    fresh.connect(node);
    if (source) {
      source.disconnect();
      release(stream);
    }
    source = fresh;
    stream = next;
    current = id;
    next.getTracks().forEach((track) => track.addEventListener('ended', () => void lost(next)));
  };

  const swap = async (id: string) => {
    const mine = ++asked;
    const next = await capture(id);
    if (closed || mine < used) return release(next);
    try {
      connect(next, id);
    } catch (err) {
      release(next);
      throw err;
    }
    used = mine;
  };

  const setInput = (id: string) => {
    const done = swap(id);
    pending = done.catch(() => {});
    return done;
  };

  const lost = async (gone: MediaStream) => {
    await pending; // una scelta in corso vale più del ripiego
    if (closed || gone !== stream) return;
    setInput('').then(
      () => onLost(true),
      () => onLost(false),
    );
  };

  try {
    await audio.audioWorklet.addModule(workletUrl);
    node = new AudioWorkletNode(audio, 'microphone');
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onChunk(e.data);
    connect(stream, current);
    // Il nodo non scrive niente in uscita: collegato, il browser lo fa girare
    node.connect(audio.destination);
    await audio.resume();
  } catch (err) {
    stop();
    throw err;
  }
  return {
    // Solo `enabled`: richiudere e riaprire il microfono cambierebbe l'uscita di un telefono
    setMuted: (value) => {
      muted = value;
      stream.getAudioTracks().forEach((track) => (track.enabled = !muted));
    },
    setInput,
    stop,
    get deviceId() {
      return current;
    },
    sampleRate: audio.sampleRate,
  };
}

/** La voce dell'agente: i pezzi suonano uno dopo l'altro. Va creato dentro un clic, o il browser non lo fa suonare.
 *
 * Due percorsi. `direct`: l'uscita del contesto audio (con `setSinkId` del contesto dove c'è). `element`: il contesto scrive in
 * un flusso che suona un elemento `<audio>`, l'unico su cui Firefox e iPhone lasciano scegliere l'uscita. */
export class CallSpeaker {
  private readonly audio = new AudioContext();
  private readonly playing = new Set<AudioBufferSourceNode>();
  private at = 0;
  private held = false;
  private readonly letGo = keepRunning(this.audio, () => !this.held);
  private element: HTMLAudioElement | null = null;
  private stream: MediaStreamAudioDestinationNode | null = null;
  /** Dove vanno le voci. */
  private out: AudioNode = this.audio.destination;
  private readonly method: OutputMethod;
  private readonly onPlayError: (err: unknown, inUse: boolean) => void;

  constructor(method: OutputMethod = 'none', onPlayError: (err: unknown, inUse: boolean) => void = () => {}) {
    this.method = method;
    this.onPlayError = onPlayError;
  }

  get path(): 'direct' | 'element' {
    return this.out === this.stream ? 'element' : 'direct';
  }

  get sampleRate() {
    return this.audio.sampleRate;
  }

  /** Crea l'elemento e lo fa partire senza usarlo ancora: dentro un tocco, così dopo si può passare di là. */
  prepareElement() {
    if (!this.element) {
      this.stream = this.audio.createMediaStreamDestination();
      this.element = new Audio();
      this.element.setAttribute('playsinline', '');
      this.element.srcObject = this.stream.stream;
      this.element.addEventListener('pause', this.replay);
      document.addEventListener('visibilitychange', this.replay);
    }
    this.element.play().catch((err: unknown) => {
      if ((err as { name?: string } | null)?.name === 'AbortError') return; // fermato da noi
      const inUse = this.path === 'element';
      if (inUse) this.route(this.audio.destination); // un elemento che non parte sarebbe una chiamata muta
      this.onPlayError(err, inUse);
    });
  }

  useElement() {
    this.prepareElement();
    this.route(this.stream!);
  }

  useDirect() {
    this.route(this.audio.destination);
    this.element?.pause();
  }

  /** L'uscita scelta ('' = predefinita). Da chiamare direttamente dal tocco: `setSinkId` parte senza attese davanti. */
  async setOutput(deviceId: string): Promise<void> {
    if (this.method === 'context') return (this.audio as AudioContext & { setSinkId: (id: string) => Promise<void> }).setSinkId(deviceId);
    this.useElement();
    return this.element!.setSinkId(deviceId);
  }

  play(pcm: ArrayBuffer, sampleRate: number) {
    const samples = pcmReader()(new Uint8Array(pcm));
    if (samples.length === 0) return;
    const buffer = this.audio.createBuffer(1, samples.length, sampleRate);
    buffer.copyToChannel(samples, 0);
    const source = this.audio.createBufferSource();
    source.buffer = buffer;
    source.connect(this.out);
    source.onended = () => this.playing.delete(source);
    this.playing.add(source);
    this.at = Math.max(this.at, this.audio.currentTime + 0.03);
    source.start(this.at);
    this.at += buffer.duration;
  }

  /** L'utente parla sopra: silenzio, ma da qui si può riprendere. */
  hold() {
    this.held = true;
    void this.audio.suspend();
  }

  resume() {
    this.held = false;
    void this.audio.resume();
  }

  /** Butta ciò che resta da dire. */
  clear() {
    this.playing.forEach((source) => source.stop());
    this.playing.clear();
    this.at = 0;
    this.resume();
  }

  close() {
    this.letGo();
    document.removeEventListener('visibilitychange', this.replay);
    this.playing.forEach((source) => source.stop());
    this.playing.clear();
    if (this.element) {
      this.out = this.audio.destination; // così la pausa non lo fa ripartire
      this.element.pause();
      this.element.srcObject = null;
      this.stream!.stream.getTracks().forEach((track) => track.stop());
    }
    void this.audio.close();
  }

  /** Le voci già in coda passano anche loro di là, agli stessi tempi. */
  private route(node: AudioNode) {
    if (node === this.out) return;
    this.out = node;
    this.playing.forEach((source) => {
      source.disconnect();
      source.connect(node);
    });
  }

  /** Una telefonata ferma anche l'elemento: quando si può, riparte. */
  private readonly replay = () => {
    if (this.path === 'element' && this.element!.paused && document.visibilityState === 'visible') this.element!.play().catch(() => {});
  };
}
