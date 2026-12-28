// La scelta di microfono e uscita in una chiamata: la barra vera, con la voce e il microfono finti.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const { speaker, microphone, openMicrophone, CallSpeaker } = vi.hoisted(() => {
  const speaker = {
    path: 'direct',
    sampleRate: 48000,
    play: vi.fn(), hold: vi.fn(), resume: vi.fn(), clear: vi.fn(), close: vi.fn(),
    prepareElement: vi.fn(), useElement: vi.fn(), useDirect: vi.fn(), setOutput: vi.fn(),
  };
  return {
    speaker,
    microphone: { deviceId: '', sampleRate: 16000, setMuted: vi.fn(), stop: vi.fn(), setInput: vi.fn() },
    openMicrophone: vi.fn(),
    CallSpeaker: vi.fn(function () {
      return speaker;
    }),
  };
});
vi.mock('../../utils/callAudio', () => ({ CallSpeaker, openMicrophone }));

class FakeSocket extends EventTarget {
  static readonly OPEN = 1;
  static last: FakeSocket;
  readyState = 1;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() {
    super();
    FakeSocket.last = this;
    setTimeout(() => this.dispatchEvent(new Event('open')));
  }
  send() {}
  close() {
    this.readyState = 3;
  }
}

type Device = { kind: string; deviceId: string; label: string };
const mic = (id: string, label: string): Device => ({ kind: 'audioinput', deviceId: id, label });
const out = (id: string, label: string): Device => ({ kind: 'audiooutput', deviceId: id, label });
const MICS = [mic('m1', 'Microfono interno'), mic('m2', 'Cuffie con microfono')];
const OUTS = [out('s1', 'Altoparlanti'), out('s2', 'Cassa Bluetooth')];

let devices: Device[];
let media: EventTarget;

/** Il browser della prova: `ios`, `android` o un computer dove l'uscita si sceglie sul contesto. */
function browser(platform: 'desktop' | 'ios' | 'android') {
  const ua = platform === 'android' ? 'Mozilla/5.0 (Linux; Android 15) Chrome/150' : 'Mozilla/5.0 prova';
  media = Object.assign(new EventTarget(), { getUserMedia: vi.fn(), enumerateDevices: vi.fn(async () => devices) });
  vi.stubGlobal('navigator', { userAgent: ua, mediaDevices: media, clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
  vi.stubGlobal('CSS', { supports: () => platform === 'ios' });
  vi.stubGlobal('AudioContext', class { setSinkId() {} });
  vi.stubGlobal('HTMLMediaElement', class { setSinkId() {} });
}

function setup() {
  mockBackend({
    'GET /v1/models': () => jsonResponse({ providers: [], default: null }),
    'GET /v1/voice': () => jsonResponse({ listen: true, speak: true, max_seconds: 300 }),
  });
  render(
    <ThemeProvider>
      <Chat currentThreadId={null} messages={[]} onSendMessage={vi.fn()} onCallTurn={vi.fn()} isLoading={false} error={null} onClearError={() => {}} />
    </ThemeProvider>,
  );
}

async function call() {
  (FakeSocket as { last?: FakeSocket }).last = undefined;
  fireEvent.click(await screen.findByRole('button', { name: 'Chiama' }));
  await waitFor(() => expect(FakeSocket.last?.onmessage).toBeTruthy());
}
const hangUp = () => fireEvent.click(screen.getByRole('button', { name: 'Chiudi la chiamata' }));
const panel = () => fireEvent.click(screen.getByRole('button', { name: 'Audio' }));
const list = (name: string) => screen.queryByRole('group', { name });
const radio = (group: string, name: string) => within(screen.getByRole('group', { name: group })).getByRole('radio', { name }) as HTMLInputElement;
const test = () => screen.queryByRole('checkbox', { name: 'Prova l\'altoparlante' }) as HTMLInputElement | null;
const saved = () => JSON.parse(localStorage.getItem('call_audio') ?? '{}');
const save = (choice: object) => localStorage.setItem('call_audio', JSON.stringify(choice));
const order = (fn: ReturnType<typeof vi.fn>) => fn.mock.invocationCallOrder[0];

describe('Chat: l\'audio di una chiamata', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    Element.prototype.scrollIntoView = vi.fn();
    devices = [...MICS, ...OUTS];
    speaker.path = 'direct';
    speaker.useElement.mockImplementation(() => void (speaker.path = 'element'));
    speaker.useDirect.mockImplementation(() => void (speaker.path = 'direct'));
    speaker.setOutput.mockResolvedValue(undefined);
    microphone.deviceId = '';
    microphone.setInput.mockImplementation(async (id: string) => void (microphone.deviceId = id));
    openMicrophone.mockImplementation(async (_chunk, _lost, id: string) => {
      microphone.deviceId = id;
      return microphone;
    });
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('MediaRecorder', class {});
  });
  afterEach(cleanup);

  it('elenca microfoni e uscite, «Predefinito» per primo, e ricorda la scelta', async () => {
    browser('desktop');
    setup();
    await call();
    expect(CallSpeaker).toHaveBeenCalledWith('context', expect.any(Function));
    expect(list('Microfono')).toBeNull(); // il pannello si apre a richiesta
    panel();
    await screen.findByRole('radio', { name: 'Cassa Bluetooth' });
    expect(within(list('Microfono')!).getAllByRole('radio').map((r) => r.closest('label')!.textContent)).toEqual([
      'Predefinito',
      'Microfono interno',
      'Cuffie con microfono',
    ]);
    expect(radio('Uscita', 'Predefinito').checked).toBe(true);

    fireEvent.click(radio('Microfono', 'Cuffie con microfono'));
    expect(microphone.setInput).toHaveBeenCalledWith('m2');
    await waitFor(() => expect(radio('Microfono', 'Cuffie con microfono').checked).toBe(true));
    fireEvent.click(radio('Uscita', 'Cassa Bluetooth'));
    expect(speaker.setOutput).toHaveBeenCalledWith('s2'); // dentro il clic
    await waitFor(() => expect(radio('Uscita', 'Cassa Bluetooth').checked).toBe(true));
    expect(saved()).toMatchObject({ input: 'm2', output: 's2' });

    hangUp();
    speaker.setOutput.mockClear();
    await call();
    expect(openMicrophone.mock.calls.at(-1)![2]).toBe('m2');
    await waitFor(() => expect(speaker.setOutput).toHaveBeenCalledWith('s2'));
    panel();
    await waitFor(() => expect(radio('Uscita', 'Cassa Bluetooth').checked).toBe(true));
  });

  it('una scelta ricordata che non c\'è più si ignora', async () => {
    browser('desktop');
    save({ output: 'sparita' });
    setup();
    await call();
    panel();
    await screen.findByRole('radio', { name: 'Cassa Bluetooth' });
    expect(speaker.setOutput).not.toHaveBeenCalled();
    expect(radio('Uscita', 'Predefinito').checked).toBe(true);
  });

  it('con una sola uscita c\'è la riga al posto dell\'elenco', async () => {
    browser('desktop');
    devices = [...MICS, OUTS[0]];
    setup();
    await call();
    panel();
    await screen.findByRole('radio', { name: 'Cuffie con microfono' });
    expect(list('Uscita')).toBeNull();
    expect(screen.getByText(/Per cambiare uscita usa il Centro di Controllo/)).toBeTruthy();
    expect(test()).toBeNull();
  });

  it('su Android l\'uscita non si sceglie, e lo dice', async () => {
    browser('android');
    setup();
    await call();
    panel();
    await screen.findByRole('radio', { name: 'Cuffie con microfono' });
    expect(list('Uscita')).toBeNull();
    expect(screen.getByText('Su Android la scelta del microfono cambia anche l\'uscita.')).toBeTruthy();
    expect(test()).toBeNull();
    expect(speaker.useElement).not.toHaveBeenCalled();
  });

  it('dice di toccare di nuovo se il browser rifiuta l\'uscita, e resta quella di prima', async () => {
    browser('desktop');
    setup();
    await call();
    panel();
    speaker.setOutput.mockRejectedValue(new DOMException('gesto', 'NotAllowedError'));
    fireEvent.click(await screen.findByRole('radio', { name: 'Cassa Bluetooth' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Tocca di nuovo per cambiare uscita.');
    expect(radio('Uscita', 'Predefinito').checked).toBe(true);
    expect(saved().output).toBeUndefined();
    expect(screen.getByText(/Ultimo errore: NotAllowedError: gesto/)).toBeTruthy();
  });

  it('un elemento che non parte lo dice nel pannello; uno solo preparato resta nei dettagli', async () => {
    browser('ios');
    devices = [MICS[0]];
    setup();
    await call();
    panel();
    const playFailed = (CallSpeaker.mock.calls[0] as unknown as [string, (err: unknown, inUse: boolean) => void])[1];
    act(() => playFailed(new DOMException('fermo', 'NotAllowedError'), false));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText(/Ultimo errore: NotAllowedError: fermo/)).toBeTruthy();
    act(() => playFailed(new DOMException('gesto', 'NotAllowedError'), true));
    expect(screen.getByRole('alert').textContent).toBe('Tocca di nuovo per cambiare uscita.');
  });

  it('un microfono che non si apre lascia quello di prima', async () => {
    browser('desktop');
    setup();
    await call();
    panel();
    microphone.setInput.mockRejectedValue(new DOMException('occupato', 'NotReadableError'));
    fireEvent.click(await screen.findByRole('radio', { name: 'Cuffie con microfono' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Non riesco a usare il microfono. Resta quello di prima.');
    expect(radio('Microfono', 'Predefinito').checked).toBe(true);
    expect(saved().input).toBeUndefined();
  });

  it('un microfono staccato e sostituito si dice, e la chiamata continua', async () => {
    browser('desktop');
    save({ input: 'm2' });
    setup();
    await call();
    panel();
    await waitFor(() => expect(radio('Microfono', 'Cuffie con microfono').checked).toBe(true));
    microphone.deviceId = '';
    act(() => openMicrophone.mock.calls[0][1](true));
    expect(screen.getByText('Il microfono si è scollegato: ora uso quello predefinito.')).toBeTruthy();
    expect(screen.getByRole('group', { name: 'Chiamata in corso' })).toBeTruthy();
    expect(radio('Microfono', 'Predefinito').checked).toBe(true);
    act(() => openMicrophone.mock.calls[0][1](false));
    expect(screen.queryByRole('group', { name: 'Chiamata in corso' })).toBeNull();
  });

  it('un\'uscita che sparisce torna al predefinito', async () => {
    browser('desktop');
    setup();
    await call();
    panel();
    fireEvent.click(await screen.findByRole('radio', { name: 'Cassa Bluetooth' }));
    await waitFor(() => expect(radio('Uscita', 'Cassa Bluetooth').checked).toBe(true));
    devices = [...MICS, OUTS[0], out('s3', 'Cuffie')];
    await act(async () => void media.dispatchEvent(new Event('devicechange')));
    expect(speaker.setOutput).toHaveBeenLastCalledWith('');
    expect(radio('Uscita', 'Predefinito').checked).toBe(true);
    expect(screen.getByRole('radio', { name: 'Cuffie' })).toBeTruthy();
    expect(saved().output).toBe('s2'); // quando torna, vale ancora
  });

  it('su iPhone senza uscite elencate resta il percorso di prima, e l\'altoparlante si può provare', async () => {
    browser('ios');
    devices = [MICS[0]];
    setup();
    await call();
    expect(speaker.prepareElement).toHaveBeenCalled(); // dal tocco, prima che il microfono risponda
    expect(order(speaker.prepareElement)).toBeLessThan(order(openMicrophone));
    expect(speaker.useElement).not.toHaveBeenCalled();
    await waitFor(() => expect(speaker.useDirect).toHaveBeenCalled());
    panel();
    expect(test()!.checked).toBe(false);
    expect(screen.getByText(/Centro di Controllo/)).toBeTruthy();
    fireEvent.click(test()!);
    expect(speaker.useElement).toHaveBeenCalledTimes(1);
    expect(test()!.checked).toBe(true);
    expect(screen.getByText(/Percorso: elemento <audio>/)).toBeTruthy();
    expect(saved().speakerTest).toBe(true);

    hangUp();
    speaker.path = 'direct';
    speaker.useElement.mockClear();
    openMicrophone.mockClear();
    await call();
    expect(order(speaker.useElement)).toBeLessThan(order(openMicrophone)); // ricordata: parte dal tocco
    panel();
    fireEvent.click(test()!);
    expect(speaker.path).toBe('direct');
    expect(test()!.checked).toBe(false);
    expect(saved().speakerTest).toBe(false);
  });

  it('su iPhone con le uscite elencate usa l\'elemento, e al tocco dopo sceglie subito quella ricordata', async () => {
    browser('ios');
    devices = [MICS[0], out('s1', 'Altoparlante'), out('s2', 'Ricevitore')];
    save({ output: 's1' });
    setup();
    await call();
    // Alla prima chiamata l'elenco arriva dopo il tocco: niente setSinkId
    await waitFor(() => expect(speaker.useElement).toHaveBeenCalled());
    expect(speaker.setOutput).not.toHaveBeenCalled();
    panel();
    expect(test()!.checked).toBe(true); // scelto da solo, ma si può lasciare
    expect(radio('Uscita', 'Predefinito').checked).toBe(true);

    hangUp();
    speaker.path = 'direct';
    vi.clearAllMocks();
    await call();
    expect(speaker.setOutput).toHaveBeenCalledWith('s1');
    expect(order(speaker.setOutput)).toBeLessThan(order(openMicrophone));

    panel();
    fireEvent.click(test()!);
    expect(speaker.path).toBe('direct');
    hangUp();
    vi.clearAllMocks();
    await call();
    await waitFor(() => expect(speaker.useDirect).toHaveBeenCalled());
    expect(speaker.useElement).not.toHaveBeenCalled(); // chi l'ha lasciato non ci torna da solo
    expect(speaker.setOutput).not.toHaveBeenCalled();
  });

  it('su iPhone un\'uscita che sparisce torna al percorso diretto, senza setSinkId fuori da un tocco', async () => {
    browser('ios');
    devices = [MICS[0], out('s1', 'Altoparlante'), out('s2', 'Ricevitore')];
    setup();
    await call();
    panel();
    fireEvent.click(await screen.findByRole('radio', { name: 'Ricevitore' }));
    await waitFor(() => expect(radio('Uscita', 'Ricevitore').checked).toBe(true));
    speaker.setOutput.mockClear();
    devices = [MICS[0], out('s1', 'Altoparlante'), out('s3', 'Cuffie')];
    await act(async () => void media.dispatchEvent(new Event('devicechange')));
    expect(speaker.setOutput).not.toHaveBeenCalled();
    expect(speaker.path).toBe('direct');
  });

  it('il testo dei dettagli si copia', async () => {
    browser('desktop');
    setup();
    await call();
    panel();
    await screen.findByRole('radio', { name: 'Cassa Bluetooth' });
    fireEvent.click(screen.getByRole('button', { name: 'Copia' }));
    await screen.findByText('Copiato.');
    const copied = vi.mocked(navigator.clipboard.writeText).mock.calls[0][0];
    expect(copied).toContain('- uscita: Cassa Bluetooth');
    expect(copied).toContain('Frequenza: uscita 48000 Hz, microfono 16000 Hz');
    expect(copied).not.toContain('s2');
    vi.mocked(navigator.clipboard.writeText).mockRejectedValue(new Error('no'));
    fireEvent.click(screen.getByRole('button', { name: 'Copia' }));
    expect(await screen.findByText('Non riesco a copiare: seleziona il testo.')).toBeTruthy();
  });
});
