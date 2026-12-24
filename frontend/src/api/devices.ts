// I dispositivi (backend: docs/channels/DEVICES_DESIGN.md, sezione 3). La chiave in chiaro c'è solo nelle risposte che la
// creano: chi la riceve la mostra una volta e non la conserva.
import { http } from './http';

export type DeviceKind = 'speaker' | 'wearable' | 'glasses' | 'phone' | 'other';
export type DeviceInput = 'audio' | 'text' | 'image';
export type DeviceOutput = 'audio' | 'text' | 'screen';
export type DeviceClearance = 'public' | 'internal' | 'private';

export interface Device {
  id: string;
  name: string;
  room: string;
  kind: DeviceKind;
  inputs: DeviceInput[];
  outputs: DeviceOutput[];
  clearance: DeviceClearance;
  enabled: boolean;
  created_at: string;
  last_seen: string | null;
}

export type DeviceFields = Pick<Device, 'name' | 'room' | 'kind' | 'inputs' | 'outputs' | 'clearance' | 'enabled'>;

export interface IssuedKey {
  device: Device;
  key: string;
}

const path = (id: string) => `/devices/${encodeURIComponent(id)}`;

export function listDevices(): Promise<Device[]> {
  return http.get('/devices');
}

export function createDevice(fields: DeviceFields): Promise<IssuedKey> {
  return http.post('/devices', fields);
}

/** Solo i campi mandati cambiano. */
export function changeDevice(id: string, changes: Partial<DeviceFields>): Promise<Device> {
  return http.patch(path(id), changes);
}

export function deleteDevice(id: string): Promise<void> {
  return http.delete(path(id));
}

/** Una chiave nuova: quella di prima smette di valere. */
export function newDeviceKey(id: string): Promise<IssuedKey> {
  return http.post(`${path(id)}/key`);
}

/** I due indirizzi da mettere sul dispositivo, presi da quello con cui è aperta l'app. */
export function deviceAddresses({ protocol, host }: Pick<Location, 'protocol' | 'host'> = window.location) {
  return {
    call: `${protocol === 'https:' ? 'wss:' : 'ws:'}//${host}/v1/devices/call`,
    message: `${protocol}//${host}/v1/devices/message`,
  };
}
