// L'audio di una chiamata: il microfono a pezzi verso il server, e la voce dell'agente che si può sospendere e buttare.
import workletUrl from './micWorklet.js?url&no-inline';
import { pcmReader } from './audio';

export interface Microphone {
  setMuted: (muted: boolean) => void;
  stop: () => void;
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

/** Apre il microfono (lancia l'errore del browser se non si può) e ne manda i pezzi: PCM a 16 bit, mono, 16 kHz. `onLost`: è
 * stato staccato, o il permesso tolto. */
export async function openMicrophone(onChunk: (pcm: ArrayBuffer) => void, onLost: () => void): Promise<Microphone> {
  // Il browser toglie dal microfono la voce che esce dall'altoparlante: senza, l'agente interromperebbe sé stesso
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const audio = new AudioContext();
  const letGo = keepRunning(audio);
  const stop = () => {
    letGo();
    stream.getTracks().forEach((track) => track.stop()); // non fa partire `ended`: quello è solo del browser
    void audio.close();
  };
  try {
    await audio.audioWorklet.addModule(workletUrl);
    const node = new AudioWorkletNode(audio, 'microphone');
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onChunk(e.data);
    audio.createMediaStreamSource(stream).connect(node);
    // Il nodo non scrive niente in uscita: collegato, il browser lo fa girare
    node.connect(audio.destination);
    await audio.resume();
  } catch (err) {
    stop();
    throw err;
  }
  stream.getTracks().forEach((track) => track.addEventListener('ended', onLost));
  return { setMuted: (muted) => stream.getAudioTracks().forEach((track) => (track.enabled = !muted)), stop };
}

/** La voce dell'agente: i pezzi suonano uno dopo l'altro. Va creato dentro un clic, o il browser non lo fa suonare. */
export class CallSpeaker {
  private readonly audio = new AudioContext();
  private readonly playing = new Set<AudioBufferSourceNode>();
  private at = 0;
  private held = false;
  private readonly letGo = keepRunning(this.audio, () => !this.held);

  play(pcm: ArrayBuffer, sampleRate: number) {
    const samples = pcmReader()(new Uint8Array(pcm));
    if (samples.length === 0) return;
    const buffer = this.audio.createBuffer(1, samples.length, sampleRate);
    buffer.copyToChannel(samples, 0);
    const source = this.audio.createBufferSource();
    source.buffer = buffer;
    source.connect(this.audio.destination);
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
    void this.audio.close();
  }
}
