import { describe, expect, it } from 'vitest';
import { encodeWav, isAudioFile, pcmReader } from './audio';

describe('audio', () => {
  it('il WAV ha intestazione, lunghezza e campioni limitati a 16 bit', async () => {
    const view = new DataView(await encodeWav(new Float32Array([0, 1, -2]), 16_000).arrayBuffer());
    const text = (at: number) => String.fromCharCode(...[0, 1, 2, 3].map((i) => view.getUint8(at + i)));
    expect([text(0), text(8), text(12), text(36)]).toEqual(['RIFF', 'WAVE', 'fmt ', 'data']);
    expect([view.byteLength, view.getUint32(4, true), view.getUint32(24, true), view.getUint32(40, true)]).toEqual([50, 42, 16_000, 6]);
    expect([view.getInt16(44, true), view.getInt16(46, true), view.getInt16(48, true)]).toEqual([0, 0x7fff, -0x7fff]);
  });

  it('un campione diviso tra due pezzi di rete non si perde', () => {
    const read = pcmReader();
    const bytes = new Uint8Array(new Int16Array([1000, -2000, 3000]).buffer);
    const samples = [bytes.slice(0, 3), bytes.slice(3, 4), bytes.slice(4)].flatMap((chunk) => [...read(chunk)]);
    expect(samples.map((s) => Math.round(s * 0x8000))).toEqual([1000, -2000, 3000]);
  });

  it("riconosce i file audio anche senza tipo", () => {
    expect(isAudioFile(new File([], 'nota.M4A'))).toBe(true);
    expect(isAudioFile(new File([], 'x', { type: 'audio/webm' }))).toBe(true);
    expect(isAudioFile(new File([], 'foto.png', { type: 'image/png' }))).toBe(false);
  });
});
