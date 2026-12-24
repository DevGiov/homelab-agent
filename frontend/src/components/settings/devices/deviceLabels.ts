import type { Device, DeviceClearance, DeviceFields, DeviceInput, DeviceKind, DeviceOutput } from '../../../api/devices';

export const KINDS: Array<[DeviceKind, string]> = [
  ['speaker', 'Altoparlante'],
  ['wearable', 'Da indossare (orologio, auricolare)'],
  ['glasses', 'Occhiali'],
  ['phone', 'Telefono'],
  ['other', 'Altro'],
];

export const INPUTS: Array<[DeviceInput, string]> = [
  ['audio', 'Voce'],
  ['text', 'Testo'],
  ['image', 'Immagini'],
];

export const OUTPUTS: Array<[DeviceOutput, string]> = [
  ['audio', 'Voce'],
  ['text', 'Testo'],
  ['screen', 'Schermo'],
];

export const CLEARANCES: Array<[DeviceClearance, string]> = [
  ['public', 'Solo informazioni pubbliche'],
  ['internal', 'Anche informazioni di casa (interne)'],
  ['private', 'Anche informazioni private'],
];

export const CLEARANCE_HELP = 'Fin dove possono arrivare le informazioni dette ad alta voce da questo dispositivo.';

export const labelOf = <T extends string>(list: Array<[T, string]>, id: T) => list.find(([value]) => value === id)?.[1] ?? id;

/** I soli campi cambiati rispetto al dispositivo. */
export function changedFields(device: Device, fields: DeviceFields): Partial<DeviceFields> {
  return Object.fromEntries(
    Object.entries(fields).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(device[key as keyof DeviceFields])),
  );
}

/** I valori di partenza per tipo, come li mette il server (DEVICES_DESIGN.md, sezione 2): il modulo li mostra e li manda. */
export const KIND_DEFAULTS: Record<DeviceKind, Pick<DeviceFields, 'inputs' | 'outputs' | 'clearance'>> = {
  speaker: { inputs: ['audio'], outputs: ['audio'], clearance: 'internal' },
  wearable: { inputs: ['audio'], outputs: ['audio', 'screen'], clearance: 'private' },
  glasses: { inputs: ['audio', 'image'], outputs: ['audio', 'screen'], clearance: 'private' },
  phone: { inputs: ['audio', 'text', 'image'], outputs: ['audio', 'text', 'screen'], clearance: 'private' },
  other: { inputs: ['audio', 'text'], outputs: ['audio', 'text'], clearance: 'internal' },
};
