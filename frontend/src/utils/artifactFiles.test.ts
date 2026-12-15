import { afterEach, describe, expect, it, vi } from 'vitest';
import { artifactFileName, artifactKind, downloadArtifact, formatSize, savedArtifacts } from './artifactFiles';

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

describe('artifactKind', () => {
  it("l'estensione del file salvato vince sul MIME type: un vecchio gioco HTML con MIME text/plain si apre come HTML", () => {
    expect(artifactKind({ name: 'Gioco', storage_uri: '/data/artifacts/art_1_neon.html', mime_type: 'text/plain' })).toBe('html');
    expect(artifactKind({ name: 'Gioco', storage_uri: '/x/art_1.htm', mime_type: 'text/markdown' })).toBe('html');
  });
  it('senza estensione usa il MIME type, poi il nome, poi Markdown', () => {
    expect(artifactKind({ name: 'dati', storage_uri: 'db://artifacts/a', mime_type: 'application/json' })).toBe('json');
    expect(artifactKind({ name: 'tabella', storage_uri: 'db://artifacts/a', mime_type: 'text/csv; charset=utf-8' })).toBe('csv');
    expect(artifactKind({ name: 'logo.svg', storage_uri: 'db://artifacts/a' })).toBe('svg');
    expect(artifactKind({ name: 'report', storage_uri: 'db://artifacts/a' })).toBe('markdown');
    expect(artifactKind({ name: 'report', storage_uri: '/x/art_2.md', mime_type: 'text/plain' })).toBe('markdown');
  });
  it('un file di codice o di testo semplice è testo', () => {
    expect(artifactKind({ name: 'script', storage_uri: '/x/art_3.py', mime_type: 'text/x-python' })).toBe('text');
    expect(artifactKind({ name: 'note', storage_uri: 'db://artifacts/a', mime_type: 'text/plain' })).toBe('text');
  });
});

describe('formatSize', () => {
  it('byte, KB e MB', () => {
    expect(formatSize(820)).toBe('820 B');
    expect(formatSize(12 * 1024 + 410)).toBe('12,4 KB');
    expect(formatSize(1.5 * 1024 * 1024)).toBe('1,5 MB');
    expect(formatSize(undefined)).toBe('');
  });
});

describe('savedArtifacts', () => {
  it('trova gli artefatti salvati dai passi save_artifact, senza doppioni né altri tool', () => {
    const trace = [
      { tool_name: 'web_search', result: { artifact_id: 'art_estraneo' } },
      { tool_name: 'save_artifact', result: { artifact_id: 'art_1', title: 'Gioco', mime_type: 'text/html', size: 120 } },
      { tool_name: 'save_artifact', result: { artifact_id: 'art_1' } },
      { tool_name: 'save_report', result: { artifact_id: 'art_2' } },
      { tool_name: 'save_artifact', result: { error: 'no' } },
      { tool_name: 'save_artifact' },
    ];
    expect(savedArtifacts(trace)).toEqual([
      { artifact_id: 'art_1', title: 'Gioco', mime_type: 'text/html', size: 120 },
      { artifact_id: 'art_2', title: undefined, mime_type: undefined, size: undefined },
    ]);
    expect(savedArtifacts(undefined)).toEqual([]);
  });
});

describe('downloadArtifact', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('scarica il testo con il nome e il tipo giusti, e restituisce il nome', () => {
    const blobs: Blob[] = [];
    URL.createObjectURL = vi.fn((b: Blob) => (blobs.push(b), 'blob:x'));
    URL.revokeObjectURL = vi.fn();
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download);
    });
    const name = downloadArtifact({ name: 'NEON DRIFT', storage_uri: '/x/art_1_neon.html', mime_type: 'text/html', content: '<h1>x</h1>' });
    expect(name).toBe('NEON_DRIFT.html');
    expect(downloads).toEqual(['NEON_DRIFT.html']);
    expect(blobs[0].type).toBe('text/html;charset=utf-8');
  });
});
