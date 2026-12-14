import { describe, expect, it } from 'vitest';
import { eventColor, LABEL_PALETTE, paletteColorName, readableTextColor } from './calendarLabels';

describe('eventColor', () => {
  it('prima il colore mostrato dal backend, poi quello dell\'etichetta, poi quello del calendario, poi il predefinito', () => {
    expect(eventColor({ display_color: '#111111', label: { id: 'l', name: 'L', color: '#222222' }, calendar_color: '#333333' })).toBe('#111111');
    expect(eventColor({ label: { id: 'l', name: 'L', color: '#222222' }, calendar_color: '#333333' })).toBe('#222222');
    expect(eventColor({ label: null, calendar_color: '#333333' })).toBe('#333333');
    expect(eventColor({})).toBe('#3b82f6');
  });
});

describe('tavolozza', () => {
  it('ha dieci colori diversi, esadecimali minuscoli, con un nome', () => {
    expect(LABEL_PALETTE).toHaveLength(10);
    expect(new Set(LABEL_PALETTE.map((c) => c.color)).size).toBe(10);
    expect(LABEL_PALETTE.every((c) => /^#[0-9a-f]{6}$/.test(c.color) && c.name)).toBe(true);
    expect(paletteColorName('#F97316')).toBe('Arancione');
    expect(paletteColorName('#123456')).toBe('#123456');
  });

  it('il testo sopra ogni colore è quello dei due (nero o bianco) col contrasto più alto', () => {
    const lum = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((i) => {
        const v = parseInt(hex.slice(i, i + 2), 16) / 255;
        return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const contrast = (a: string, b: string) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);
    for (const { color, name } of LABEL_PALETTE) {
      const chosen = readableTextColor(color);
      const other = chosen === '#000000' ? '#ffffff' : '#000000';
      expect(contrast(color, chosen), name).toBeGreaterThanOrEqual(contrast(color, other));
    }
    expect(readableTextColor('#eab308')).toBe('#000000');
    expect(readableTextColor('#1e3a8a')).toBe('#ffffff');
    expect(readableTextColor('boh')).toBe('#ffffff');
  });
});
