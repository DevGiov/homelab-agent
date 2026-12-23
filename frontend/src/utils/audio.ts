// Dall'audio del browser (WebM, MP4, OGG, MP3...) al WAV che il server sa leggere, e dal PCM del server ai campioni.

/** La frequenza dei modelli di trascrizione: di più sarebbe solo peso. */
const SPEECH_RATE = 16_000;

export function isAudioFile(file: File): boolean {
  return file.type.startsWith('audio/') || /\.(ogg|oga|opus|mp3|m4a|aac|wav|flac)$/i.test(file.name);
}

export function encodeWav(samples: Float32Array, sampleRate: number): Blob {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (at: number, value: string) => [...value].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, 'WAVEfmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((s, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, s)) * 0x7fff, true));
  return new Blob([view.buffer as ArrayBuffer], { type: 'audio/wav' });
}

/** Il parlato di un file audio come WAV mono a 16 kHz. Lancia un errore con una frase per l'utente. */
export async function toSpeechWav(audio: Blob, maxSeconds: number): Promise<Blob> {
  let decoded: AudioBuffer;
  try {
    // decodeAudioData ricampiona alla frequenza del contesto
    decoded = await new OfflineAudioContext(1, 1, SPEECH_RATE).decodeAudioData(await audio.arrayBuffer());
  } catch {
    throw new Error('Il browser non riesce a leggere questo audio.');
  }
  if (decoded.duration > maxSeconds) throw new Error(`L'audio è troppo lungo: al massimo ${Math.floor(maxSeconds / 60)} minuti.`);
  const mono = new Float32Array(decoded.length);
  for (let channel = 0; channel < decoded.numberOfChannels; channel++) {
    decoded.getChannelData(channel).forEach((s, i) => (mono[i] += s / decoded.numberOfChannels));
  }
  return encodeWav(mono, SPEECH_RATE);
}

/** I campioni di uno stream PCM a 16 bit: un pezzo di rete può finire a metà di un campione, che va con il successivo. */
export function pcmReader() {
  let rest = new Uint8Array(0);
  return (chunk: Uint8Array): Float32Array<ArrayBuffer> => {
    const bytes = new Uint8Array(rest.length + chunk.length);
    bytes.set(rest);
    bytes.set(chunk, rest.length);
    const count = bytes.length >> 1;
    rest = bytes.slice(count * 2);
    const view = new DataView(bytes.buffer);
    return Float32Array.from({ length: count }, (_, i) => view.getInt16(i * 2, true) / 0x8000);
  };
}
