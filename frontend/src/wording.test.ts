import { describe, expect, it } from 'vitest';
import indexHtml from '../index.html?raw';

// L'assistente è generale (docs/identity/IDENTITY_DESIGN.md): l'interfaccia non nomina l'homelab, Proxmox o un impianto.
// Restano le chiavi in localStorage, gli eventi interni e i nomi dei tool
const SOURCES = import.meta.glob(['./**/*.{ts,tsx}', '!./**/*.test.{ts,tsx}', '!./test/**'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const TECHNICAL = /'homelab[-_:][\w:-]*'|`proxmox-mcp__[\w`]*|\(`proxmox-mcp__[^)]*\)/g;
const visible = (text: string) =>
  text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|\s)\/\/.*$/gm, '')
    .replace(TECHNICAL, '');

describe('testi dell\'interfaccia', () => {
  it('non nominano homelab, Proxmox, container LXC o il vecchio nome del prodotto', () => {
    const found = Object.entries({ ...SOURCES, 'index.html': indexHtml.replaceAll('homelab-agent-theme', '') }).flatMap(([file, text]) =>
      [...visible(text).matchAll(/.*(homelab|proxmox|\bCT \d{3}\b|Main[- ]Agent).*/gi)].map((m) => `${file}: ${m[0].trim()}`),
    );
    expect(found).toEqual([]);
  });
});
