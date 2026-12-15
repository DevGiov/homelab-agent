import { describe, expect, it } from 'vitest';
import { artifactFileName } from './artifactFiles';

describe('artifactFileName', () => {
  it("usa l'estensione del file salvato: un gioco HTML si scarica come .html", () => {
    expect(artifactFileName({ name: 'NEON DRIFT gioco', storage_uri: '/data/artifacts/art_1_neon-drift.html', mime_type: 'text/plain' }))
      .toBe('NEON_DRIFT_gioco.html');
  });
  it('senza estensione nel file usa il MIME type, poi Markdown', () => {
    expect(artifactFileName({ name: 'dati', storage_uri: 'db://artifacts/art_2', mime_type: 'application/json' })).toBe('dati.json');
    expect(artifactFileName({ name: 'report', storage_uri: 'db://artifacts/art_3' })).toBe('report.md');
  });
  it('non raddoppia l’estensione e toglie i caratteri non validi nei nomi dei file', () => {
    expect(artifactFileName({ name: 'gioco.html', storage_uri: '/x/art_4_gioco.html', mime_type: 'text/html' })).toBe('gioco.html');
    expect(artifactFileName({ name: 'a/b:c?', storage_uri: '/x/art_5.md' })).toBe('abc.md');
  });
});
