// La voce (backend: app/api/routes/voice.py): trascrizione di un audio e lettura di una risposta.
import { http, postStream } from './http';

export interface VoiceStatus {
  /** C'è un modello che trascrive: il microfono compare. */
  listen: boolean;
  /** C'è una voce che legge: «Ascolta» compare. */
  speak: boolean;
  /** Durata massima di un audio da trascrivere. */
  max_seconds: number;
}

export const getVoiceStatus = (): Promise<VoiceStatus> => http.get('/voice');

/** Fa caricare il modello della voce mentre l'utente parla; se non riesce, la trascrizione lo carica da sola. */
export const warmVoice = (): Promise<unknown> => http.post('/voice/warm').catch(() => undefined);

export async function transcribe(wav: Blob): Promise<string> {
  const form = new FormData();
  form.append('file', wav, 'audio.wav');
  return (await http.post<{ text: string }>('/voice/transcribe', form)).text;
}

/** La lettura del testo: PCM a 16 bit mono, che arriva mentre il server lo sintetizza. */
export async function openSpeech(text: string, sensitivity: string | undefined, signal: AbortSignal) {
  const res = await postStream('/voice/speak', { text, sensitivity }, signal);
  return { body: res.body!, sampleRate: Number(res.headers.get('X-Sample-Rate')) || 24_000 };
}
