import type { Device } from '../api/devices';

/**
 * Il nome di una fonte della percezione. Un dispositivo manda con il suo id, o con `<id>:<parte>` (un suo microfono, per
 * esempio): allora si mostrano il suo nome, la parte e la stanza. La revisione di sé ha il suo nome; le altre fonti restano
 * con il loro id.
 */
export function sourceName(sourceId: string, devices: readonly Device[]): string {
  if (sourceId === 'review') return 'Dalla revisione';
  const device = devices.find((d) => d.id === sourceId || sourceId.startsWith(`${d.id}:`));
  if (!device) return sourceId;
  const part = sourceId.slice(device.id.length + 1);
  return [part ? `${device.name} (${part})` : device.name, device.room].filter(Boolean).join(' · ');
}
