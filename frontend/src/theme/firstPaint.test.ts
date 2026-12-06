import { describe, expect, it } from 'vitest';
import indexHtml from '../../index.html?raw';
import { THEMES } from './themes';

// Lo script inline di index.html applica il tema salvato prima del primo disegno: i colori che porta
// sono una copia di quelli di themes.ts, e questo test li tiene uguali.
const inline = /var themes = (\{.*?\});/.exec(indexHtml)?.[1];
const copy: Record<string, [string, string]> = inline ? JSON.parse(inline) : {};

describe('primo disegno: tema e meta', () => {
  it('lo script inline porta lo sfondo e il testo di ogni tema', () => {
    expect(Object.keys(copy).sort()).toEqual(Object.keys(THEMES).sort());
    for (const [id, theme] of Object.entries(THEMES)) expect(copy[id], id).toEqual([theme.colors.bg, theme.colors.fg]);
  });

  it('lo script gira prima del bundle e legge la chiave del tema salvato', () => {
    expect(indexHtml.indexOf('var themes')).toBeLessThan(indexHtml.indexOf('src="/src/main.tsx"'));
    expect(indexHtml).toContain("localStorage.getItem('homelab-agent-theme')");
  });

  it('c\'è il colore della barra del browser', () => {
    expect(indexHtml).toMatch(/<meta name="theme-color" content="#[0-9a-f]{6}"/i);
  });

  it('il corpo non fissa uno sfondo scuro che il tema chiaro dovrebbe scavalcare', () => {
    expect(/<body[^>]*class="[^"]*\bbg-slate-950\b/.test(indexHtml)).toBe(false);
  });
});
