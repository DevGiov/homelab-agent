import { afterEach, describe, expect, it, vi } from 'vitest';
import { audioRoute, diagnosticText, listAudioDevices } from './audioRoute';

const CHROME = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Safari/537.36';
const SAFARI = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15';
const ANDROID = 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Mobile Safari/537.36';
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1';

/** Un browser con le funzioni indicate. */
function browser({ ua = CHROME, vendor = '', ios = false, context = false, element = false, devices = [] as Array<Partial<MediaDeviceInfo>> }) {
  vi.stubGlobal('navigator', { userAgent: ua, vendor, mediaDevices: { enumerateDevices: vi.fn().mockResolvedValue(devices) } });
  vi.stubGlobal('CSS', { supports: (name: string) => ios && name === '-webkit-touch-callout' });
  vi.stubGlobal('AudioContext', context ? class { setSinkId() {} } : class {});
  vi.stubGlobal('HTMLMediaElement', element ? class { setSinkId() {} } : class {});
}

afterEach(() => vi.unstubAllGlobals());

describe('che cosa si può scegliere qui', () => {
  it.each([
    ['Chrome sul computer', { context: true, element: true, vendor: 'Google Inc.' }, 'other', 'context'],
    ['Firefox sul computer', { element: true, ua: 'Mozilla/5.0 (X11; Linux x86_64; rv:150.0) Gecko/20100101 Firefox/150.0' }, 'other', 'element'],
    ['un browser senza setSinkId', {}, 'other', 'none'],
    ['Android, anche se ha le funzioni', { ua: ANDROID, context: true, element: true }, 'android', 'none'],
    ['Safari sul computer', { ua: SAFARI, vendor: 'Apple Computer, Inc.', element: true }, 'safari', 'none'],
    ['iPhone 18.4 o più', { ua: IPHONE, vendor: 'Apple Computer, Inc.', ios: true, element: true }, 'ios', 'element'],
    ['iPhone più vecchio', { ua: IPHONE, vendor: 'Apple Computer, Inc.', ios: true }, 'ios', 'none'],
    // iPad chiede le pagine come un Mac: lo dice la funzione, non il nome
    ['iPad', { ua: SAFARI, vendor: 'Apple Computer, Inc.', ios: true, element: true }, 'ios', 'element'],
  ])('%s', (_name, features, platform, method) => {
    browser(features);
    expect(audioRoute()).toEqual({ platform, method });
  });
});

describe('i dispositivi elencati', () => {
  it('lascia fuori quelli senza permesso e il «default», con le etichette del sistema', async () => {
    browser({
      devices: [
        { kind: 'audioinput', deviceId: 'default', label: 'Default' },
        { kind: 'audioinput', deviceId: '', label: '' },
        { kind: 'audioinput', deviceId: 'm1', label: 'Cuffie' },
        { kind: 'audiooutput', deviceId: 's1', label: 'Altoparlante' },
        { kind: 'audiooutput', deviceId: 's2', label: '' },
        { kind: 'videoinput', deviceId: 'v1', label: 'Camera' },
      ],
    });
    expect(await listAudioDevices()).toEqual({
      inputs: [{ id: 'm1', label: 'Cuffie' }],
      outputs: [{ id: 's1', label: 'Altoparlante' }, { id: 's2', label: 'Uscita 2' }],
    });
  });

  it('senza enumerateDevices non ce ne sono', async () => {
    vi.stubGlobal('navigator', { userAgent: CHROME });
    expect(await listAudioDevices()).toEqual({ inputs: [], outputs: [] });
  });
});

describe('il testo per capire un guasto', () => {
  const base = {
    platform: 'ios' as const,
    method: 'element' as const,
    path: 'element' as const,
    devices: { inputs: [{ id: 'segreto-1', label: 'Microfono iPhone' }], outputs: [{ id: 'segreto-2', label: 'Altoparlante' }] },
    input: '',
    output: 'segreto-2',
    outputRate: 48000,
    lastError: 'NotAllowedError: no',
  };

  it('dice piattaforma, percorso, dispositivi, scelte, frequenze ed errore, senza identificativi', () => {
    browser({ ua: IPHONE, ios: true, element: true });
    const text = diagnosticText(base);
    for (const line of [
      'Piattaforma: ios',
      'Percorso: elemento <audio>',
      '- microfono: Microfono iPhone',
      '- uscita: Altoparlante',
      'Microfono scelto: Predefinito',
      'Uscita scelta: Altoparlante',
      'Frequenza: uscita 48000 Hz, microfono non nota',
      'Ultimo errore: NotAllowedError: no',
      `Browser: ${IPHONE}`,
    ])
      expect(text).toContain(line);
    expect(text).not.toContain('segreto');
    expect(diagnosticText({ ...base, path: 'direct', output: '' })).toContain('Percorso: diretto (Web Audio)');
  });
});
