// Da dove entra e dove esce la voce di una chiamata: che cosa il browser elenca e che cosa lascia scegliere. Si guarda
// che cosa c'è, senza provare `setSinkId`: su iPhone una chiamata fuori da un tocco può spegnerlo per tutta la pagina.

export type AudioPlatform = 'ios' | 'android' | 'safari' | 'other';
/** Come si sceglie l'uscita: sul contesto audio, su un elemento `<audio>`, o per niente. */
export type OutputMethod = 'context' | 'element' | 'none';

export interface AudioRoute {
  platform: AudioPlatform;
  method: OutputMethod;
}

export interface AudioDevice {
  id: string;
  label: string;
}

export interface AudioDevices {
  inputs: AudioDevice[];
  outputs: AudioDevice[];
}

export const NO_DEVICES: AudioDevices = { inputs: [], outputs: [] };

export function audioPlatform(): AudioPlatform {
  // Android ha un solo elenco: scegliere il microfono sposta anche l'uscita, e le funzioni presenti non lo dicono
  if (/Android/i.test(navigator.userAgent)) return 'android';
  // Questa proprietà la conosce solo il WebKit di iPhone e iPad, con qualsiasi browser
  if (globalThis.CSS?.supports?.('-webkit-touch-callout', 'none')) return 'ios';
  // Safari sul computer: la scelta dell'uscita non si offre
  if (navigator.vendor?.startsWith('Apple') && /Safari\//.test(navigator.userAgent)) return 'safari';
  return 'other';
}

const has = (type: { prototype: object } | undefined, name: string) => !!type && name in type.prototype;

export const contextSink = () => has(globalThis.AudioContext, 'setSinkId');
export const elementSink = () => has(globalThis.HTMLMediaElement, 'setSinkId');

export function audioRoute(): AudioRoute {
  const platform = audioPlatform();
  let method: OutputMethod = 'none';
  if (platform === 'ios') method = elementSink() ? 'element' : 'none';
  else if (platform === 'other') method = contextSink() ? 'context' : elementSink() ? 'element' : 'none';
  return { platform, method };
}

/** I dispositivi che il browser elenca, con il nome del sistema: ci sono solo dopo il permesso del microfono. */
export async function listAudioDevices(): Promise<AudioDevices> {
  const found = (await navigator.mediaDevices?.enumerateDevices?.()) ?? [];
  const of = (kind: MediaDeviceKind, name: string) =>
    found
      // `default` è il «Predefinito» che la pagina mette già da sé
      .filter((d) => d.kind === kind && d.deviceId && d.deviceId !== 'default')
      .map((d, i) => ({ id: d.deviceId, label: d.label || `${name} ${i + 1}` }));
  return { inputs: of('audioinput', 'Microfono'), outputs: of('audiooutput', 'Uscita') };
}

export interface AudioDiagnostic extends AudioRoute {
  path: 'direct' | 'element';
  devices: AudioDevices;
  input: string;
  output: string;
  outputRate?: number;
  microphoneRate?: number;
  lastError: string;
}

/** Il testo da copiare quando su un apparecchio qualcosa non va: senza identificativi dei dispositivi. */
export function diagnosticText(d: AudioDiagnostic): string {
  const name = (list: AudioDevice[], id: string) => (id ? (list.find((x) => x.id === id)?.label ?? 'non più presente') : 'Predefinito');
  const hz = (rate?: number) => (rate ? `${rate} Hz` : 'non nota');
  const yes = (value: boolean) => (value ? 'sì' : 'no');
  const path =
    d.path === 'element' ? 'elemento <audio>' : d.method === 'context' && d.output ? 'AudioContext.setSinkId' : 'diretto (Web Audio)';
  return [
    `Piattaforma: ${d.platform}`,
    `Browser: ${navigator.userAgent}`,
    `setSinkId: contesto ${yes(contextSink())}, elemento ${yes(elementSink())}`,
    `Percorso: ${path}`,
    'Dispositivi:',
    ...d.devices.inputs.map((x) => `- microfono: ${x.label}`),
    ...d.devices.outputs.map((x) => `- uscita: ${x.label}`),
    ...(d.devices.inputs.length + d.devices.outputs.length ? [] : ['- nessuno elencato']),
    `Microfono scelto: ${name(d.devices.inputs, d.input)}`,
    `Uscita scelta: ${name(d.devices.outputs, d.output)}`,
    `Frequenza: uscita ${hz(d.outputRate)}, microfono ${hz(d.microphoneRate)}`,
    `Ultimo errore: ${d.lastError || 'nessuno'}`,
  ].join('\n');
}
