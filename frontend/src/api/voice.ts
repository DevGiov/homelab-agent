// La voce (backend: app/api/routes/voice.py): trascrizione di un audio e lettura di una risposta.
import { http, openSocket, postStream } from './http';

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

/** Dove finirà il testo: la conversazione e il modello scelto, per correggere le parole sentite male da ciò di cui si parla. */
export interface DictationTarget {
  threadId?: string | null;
  provider?: string;
  model?: string;
}

export async function transcribe(wav: Blob, { threadId, provider, model }: DictationTarget = {}): Promise<string> {
  const form = new FormData();
  form.append('file', wav, 'audio.wav');
  if (threadId) form.append('thread_id', threadId);
  if (provider) form.append('provider', provider);
  if (model) form.append('model', model);
  return (await http.post<{ text: string }>('/voice/transcribe', form)).text;
}

/** La lettura del testo: PCM a 16 bit mono, che arriva mentre il server lo sintetizza. */
export async function openSpeech(text: string, sensitivity: string | undefined, signal: AbortSignal) {
  const res = await postStream('/voice/speak', { text, sensitivity }, signal);
  return { body: res.body!, sampleRate: Number(res.headers.get('X-Sample-Rate')) || 24_000 };
}

/** Le frasi delle chiamate conservate per un giorno: quante e fino a quando, mai l'audio o le parole. */
export interface CallRecordingsSummary {
  enabled: boolean;
  count: number;
  seconds: number;
  oldest_at: string | null;
  next_expiry: string | null;
}

export const getCallRecordings = (): Promise<CallRecordingsSummary> => http.get('/voice/recordings');

export const deleteCallRecordings = (): Promise<{ deleted: number }> => http.delete('/voice/recordings');

/** La conversazione e le scelte di una chiamata: le stesse di un messaggio scritto. */
export interface CallRequest {
  threadId: string | null;
  provider?: string;
  model?: string;
  sensitivity?: string;
  reasoningEffort?: string;
}

/** Gli eventi di una chiamata (backend: app/channels/call.py). Dopo `audio` arriva un messaggio binario: PCM a 16 bit mono. */
export type CallEvent =
  | { type: 'state'; state: 'preparing' | 'listening' | 'hearing' | 'thinking' | 'speaking' }
  /** `original`: ciò che si era sentito, se il controllo l'ha corretto. */
  | { type: 'heard'; text: string; original?: string }
  /** Un rumore, un «ok», parole non rivolte all'agente: non interrompono e non diventano un messaggio. */
  | { type: 'ignored'; text: string }
  | { type: 'turn'; thread_id: string }
  | { type: 'audio'; rate: number }
  /** L'utente parla sopra: la voce si sospende, poi riprende (`resume`) o si butta (`clear`). */
  | { type: 'hold' | 'resume' | 'clear' }
  /** `keeps_audio`: le frasi di questa chiamata si conservano per un giorno. */
  | { type: 'ready'; keeps_audio: boolean }
  | { type: 'news'; task_id: string; thread_id: string; status: string }
  | { type: 'notice' | 'error'; message: string }
  | { type: 'ended'; reason: string };

export async function openCallSocket(request: CallRequest): Promise<WebSocket> {
  const { socket, apiKey } = await openSocket('/voice/call');
  socket.binaryType = 'arraybuffer';
  socket.addEventListener('open', () =>
    socket.send(
      JSON.stringify({
        type: 'start',
        api_key: apiKey,
        thread_id: request.threadId,
        provider: request.provider,
        model: request.model,
        sensitivity: request.sensitivity,
        reasoning_effort: request.reasoningEffort,
      }),
    ),
  );
  return socket;
}
