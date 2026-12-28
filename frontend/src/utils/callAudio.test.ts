import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CallSpeaker, openMicrophone } from './callAudio';

class FakeSource {
  to: unknown = null;
  buffer: { duration: number } | null = null;
  onended: (() => void) | null = null;
  readonly connect = vi.fn((node: unknown) => (this.to = node));
  readonly disconnect = vi.fn(() => (this.to = null));
  readonly start = vi.fn();
  readonly stop = vi.fn();
}

class FakeAudio extends EventTarget {
  static last: FakeAudio;
  state = 'running';
  currentTime = 0;
  readonly sampleRate = 48000;
  readonly audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) };
  readonly destination = { name: 'uscita del contesto' };
  readonly sinkDestination = { name: 'flusso', stream: fakeStream() };
  readonly voices: FakeSource[] = [];
  readonly inputs: Array<{ stream: unknown; connect: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> }> = [];
  readonly resume = vi.fn(async () => {});
  readonly suspend = vi.fn(async () => {});
  readonly close = vi.fn(async () => {});
  readonly setSinkId = vi.fn(async () => {});
  constructor() {
    super();
    FakeAudio.last = this;
  }
  createMediaStreamSource = (stream: unknown) => {
    const source = { stream, connect: vi.fn(), disconnect: vi.fn() };
    this.inputs.push(source);
    return source;
  };
  createMediaStreamDestination = () => this.sinkDestination;
  createBuffer = (_channels: number, length: number, rate: number) => ({ duration: length / rate, copyToChannel: vi.fn() });
  createBufferSource = () => {
    const source = new FakeSource();
    this.voices.push(source);
    return source;
  };
  become(state: string) {
    this.state = state;
    this.dispatchEvent(new Event('statechange'));
  }
}

class FakeElement extends EventTarget {
  static last: FakeElement | null;
  static fail: DOMException | null;
  paused = true;
  srcObject: unknown = null;
  readonly attributes: Record<string, string> = {};
  readonly calls: string[] = [];
  readonly play = vi.fn(() => {
    this.calls.push('play');
    if (FakeElement.fail) return Promise.reject(FakeElement.fail);
    this.paused = false;
    return Promise.resolve();
  });
  readonly pause = vi.fn(() => {
    this.paused = true;
    this.dispatchEvent(new Event('pause'));
  });
  readonly setSinkId = vi.fn((id: string) => {
    this.calls.push(`sink:${id}`);
    return Promise.resolve();
  });
  readonly setAttribute = (name: string, value: string) => (this.attributes[name] = value);
  constructor() {
    super();
    FakeElement.last = this;
  }
}

class FakeTrack extends EventTarget {
  enabled = true;
  readonly stop = vi.fn();
}

function fakeStream() {
  const track = new FakeTrack();
  return { track, getTracks: () => [track], getAudioTracks: () => [track] };
}
type Stream = ReturnType<typeof fakeStream>;

const worklets: unknown[] = [];
let getUserMedia: ReturnType<typeof vi.fn<(c: { audio: MediaTrackConstraints }) => Promise<Stream>>>;
/** Ogni apertura dà un flusso nuovo: qui restano in ordine. */
let opened: Stream[];
const asked = (i: number) => getUserMedia.mock.calls[i][0].audio;
const flush = () => new Promise((resolve) => setTimeout(resolve));
const pcm = () => new ArrayBuffer(96000); // un secondo a 48 kHz

beforeEach(() => {
  opened = [];
  worklets.length = 0;
  FakeElement.last = null;
  FakeElement.fail = null;
  getUserMedia = vi.fn(async (_constraints: { audio: MediaTrackConstraints }) => {
    const stream = fakeStream();
    opened.push(stream);
    return stream;
  });
  vi.stubGlobal('AudioContext', FakeAudio);
  vi.stubGlobal('Audio', FakeElement);
  vi.stubGlobal('AudioWorkletNode', class {
    port = {};
    connect = vi.fn();
    constructor() {
      worklets.push(this);
    }
  });
  vi.stubGlobal('navigator', { userAgent: 'jsdom', mediaDevices: { getUserMedia } });
});
afterEach(() => vi.unstubAllGlobals());

describe('il microfono di una chiamata', () => {
  it('chiede di togliere l\'eco, e il dispositivo scelto', async () => {
    const microphone = await openMicrophone(() => {}, () => {}, 'mic2');
    expect(asked(0)).toMatchObject({ echoCancellation: true, deviceId: { exact: 'mic2' } });
    expect(microphone.deviceId).toBe('mic2');
    expect(microphone.sampleRate).toBe(48000);
    await openMicrophone(() => {}, () => {});
    expect(asked(1)).not.toHaveProperty('deviceId');
  });

  it('un dispositivo ricordato che non c\'è più vale il predefinito; il permesso negato no', async () => {
    getUserMedia.mockRejectedValueOnce(new DOMException('manca', 'OverconstrainedError'));
    const microphone = await openMicrophone(() => {}, () => {}, 'sparito');
    expect(asked(1)).not.toHaveProperty('deviceId');
    expect(microphone.deviceId).toBe('');
    getUserMedia.mockClear();
    getUserMedia.mockRejectedValue(new DOMException('no', 'NotAllowedError'));
    await expect(openMicrophone(() => {}, () => {}, 'mic2')).rejects.toThrow('no');
    expect(getUserMedia).toHaveBeenCalledTimes(1);
  });

  it('cambia dispositivo senza rifare il contesto né il worklet, e silenziato resta silenziato', async () => {
    const microphone = await openMicrophone(() => {}, () => {});
    const audio = FakeAudio.last;
    microphone.setMuted(true);
    expect(opened[0].track.enabled).toBe(false);
    await microphone.setInput('mic2');
    expect(opened[1].track.enabled).toBe(false);
    expect(opened[0].track.stop).toHaveBeenCalled();
    expect(opened[1].track.stop).not.toHaveBeenCalled();
    expect(audio.inputs[0].disconnect).toHaveBeenCalled();
    expect(audio.inputs[1].connect).toHaveBeenCalledWith(worklets[0]);
    expect(worklets).toHaveLength(1);
    expect(FakeAudio.last).toBe(audio);
    expect(audio.close).not.toHaveBeenCalled();
    expect(microphone.deviceId).toBe('mic2');
    microphone.setMuted(false);
    expect(opened[1].track.enabled).toBe(true);
  });

  it('se il nuovo non si apre o non si collega, resta quello di prima', async () => {
    const microphone = await openMicrophone(() => {}, () => {});
    getUserMedia.mockRejectedValueOnce(new DOMException('occupato', 'NotReadableError'));
    await expect(microphone.setInput('mic2')).rejects.toThrow('occupato');
    FakeAudio.last.createMediaStreamSource = () => {
      throw new Error('frequenza diversa');
    };
    await expect(microphone.setInput('mic3')).rejects.toThrow('frequenza diversa');
    expect(opened[0].track.stop).not.toHaveBeenCalled();
    expect(opened[1].track.stop).toHaveBeenCalled(); // quello aperto e non usato non resta acceso
    expect(microphone.deviceId).toBe('');
  });

  it('vale l\'ultima scelta anche se la risposta di una vecchia arriva dopo', async () => {
    const microphone = await openMicrophone(() => {}, () => {});
    let late: (s: Stream) => void = () => {};
    const old = fakeStream();
    getUserMedia.mockReturnValueOnce(new Promise<Stream>((resolve) => (late = resolve)));
    const first = microphone.setInput('mic2');
    await microphone.setInput('mic3');
    late(old);
    await first;
    expect(old.track.stop).toHaveBeenCalled();
    expect(microphone.deviceId).toBe('mic3');
  });

  it('chiuso mentre cambia, il nuovo si spegne', async () => {
    const microphone = await openMicrophone(() => {}, () => {});
    const done = microphone.setInput('mic2');
    microphone.stop();
    await done;
    expect(opened[0].track.stop).toHaveBeenCalled();
    expect(opened[1].track.stop).toHaveBeenCalled();
    expect(FakeAudio.last.close).toHaveBeenCalledTimes(1);
    expect(FakeAudio.last.inputs).toHaveLength(1);
  });

  it('un microfono staccato passa al predefinito e lo dice; senza predefinito la chiamata non ha più microfono', async () => {
    const lost = vi.fn();
    const microphone = await openMicrophone(() => {}, lost, 'mic2');
    opened[0].track.dispatchEvent(new Event('ended'));
    await flush();
    expect(lost.mock.calls).toEqual([[true]]);
    expect(microphone.deviceId).toBe('');
    expect(asked(1)).not.toHaveProperty('deviceId');
    getUserMedia.mockRejectedValue(new DOMException('niente', 'NotFoundError'));
    opened[1].track.dispatchEvent(new Event('ended'));
    await flush();
    expect(lost.mock.calls).toEqual([[true], [false]]);
  });

  it('uno staccato mentre se ne sta scegliendo un altro non scavalca la scelta', async () => {
    const lost = vi.fn();
    const microphone = await openMicrophone(() => {}, lost);
    const done = microphone.setInput('mic2');
    opened[0].track.dispatchEvent(new Event('ended')); // su iPhone succede aprendo il nuovo
    await done;
    await flush();
    expect(lost).not.toHaveBeenCalled();
    expect(getUserMedia).toHaveBeenCalledTimes(2);
    expect(microphone.deviceId).toBe('mic2');
  });

  it('dopo una telefonata riparte, e chiuso non riparte più', async () => {
    const microphone = await openMicrophone(() => {}, () => {});
    const audio = FakeAudio.last;
    audio.resume.mockClear();
    audio.become('interrupted');
    expect(audio.resume).toHaveBeenCalledTimes(1);
    audio.become('running');
    expect(audio.resume).toHaveBeenCalledTimes(1);
    microphone.stop();
    audio.become('suspended');
    expect(audio.resume).toHaveBeenCalledTimes(1);
  });
});

describe('la voce di una chiamata', () => {
  it('senza un elemento le voci vanno all\'uscita del contesto, come prima', () => {
    const speaker = new CallSpeaker();
    speaker.play(pcm(), 48000);
    speaker.play(pcm(), 48000);
    const { voices, destination } = FakeAudio.last;
    expect(voices.map((v) => v.to)).toEqual([destination, destination]);
    expect(voices.map((v) => v.start.mock.calls[0][0])).toEqual([0.03, 1.03]); // una dopo l'altra, senza attese in più
    expect(FakeElement.last).toBeNull();
    expect(speaker.path).toBe('direct');
  });

  it('con l\'elemento le voci passano di là, comprese quelle in coda, agli stessi tempi', () => {
    const speaker = new CallSpeaker('element');
    speaker.play(pcm(), 48000);
    speaker.useElement();
    speaker.play(pcm(), 48000);
    const audio = FakeAudio.last;
    const element = FakeElement.last!;
    expect(element.srcObject).toBe(audio.sinkDestination.stream);
    expect(element.attributes).toHaveProperty('playsinline');
    expect(element.play).toHaveBeenCalled();
    expect(audio.voices.map((v) => v.to)).toEqual([audio.sinkDestination, audio.sinkDestination]);
    expect(audio.voices[0].disconnect).toHaveBeenCalled();
    expect(audio.voices.map((v) => v.start.mock.calls)).toEqual([[[0.03]], [[1.03]]]);
    expect(speaker.path).toBe('element');
  });

  it('preparare l\'elemento lo fa partire senza cambiare percorso', () => {
    const speaker = new CallSpeaker('element');
    speaker.prepareElement();
    speaker.play(pcm(), 48000);
    expect(FakeElement.last!.play).toHaveBeenCalledTimes(1);
    expect(FakeAudio.last.voices[0].to).toBe(FakeAudio.last.destination);
    expect(speaker.path).toBe('direct');
  });

  it('l\'uscita scelta sull\'elemento parte subito, senza attese davanti', () => {
    const speaker = new CallSpeaker('element');
    void speaker.setOutput('cassa');
    // Nessun `await` qui: deve essere già successo dentro il tocco
    expect(FakeElement.last!.calls).toEqual(['play', 'sink:cassa']);
    expect(speaker.path).toBe('element');
  });

  it('dove si sceglie sul contesto, l\'elemento non serve', () => {
    const speaker = new CallSpeaker('context');
    void speaker.setOutput('cassa');
    expect(FakeAudio.last.setSinkId).toHaveBeenCalledWith('cassa');
    expect(FakeElement.last).toBeNull();
    expect(speaker.path).toBe('direct');
  });

  it('un elemento che non parte non lascia la chiamata muta', async () => {
    FakeElement.fail = new DOMException('no', 'NotAllowedError');
    const failed = vi.fn();
    const speaker = new CallSpeaker('element', failed);
    speaker.useElement();
    speaker.play(pcm(), 48000);
    await flush();
    expect(speaker.path).toBe('direct');
    expect(FakeAudio.last.voices[0].to).toBe(FakeAudio.last.destination);
    expect(failed).toHaveBeenCalledWith(FakeElement.fail, true);
    speaker.prepareElement();
    await flush();
    expect(failed).toHaveBeenLastCalledWith(FakeElement.fail, false);
  });

  it('una partenza interrotta dalla pausa non è un errore', async () => {
    FakeElement.fail = new DOMException('interrotto', 'AbortError');
    const failed = vi.fn();
    const speaker = new CallSpeaker('element', failed);
    speaker.useElement();
    await flush();
    expect(failed).not.toHaveBeenCalled();
    expect(speaker.path).toBe('element');
  });

  it('fermato dal telefono riparte; tornato al percorso diretto resta fermo', () => {
    const speaker = new CallSpeaker('element');
    speaker.useElement();
    const element = FakeElement.last!;
    element.play.mockClear();
    element.pause();
    expect(element.play).toHaveBeenCalledTimes(1);
    element.play.mockClear();
    speaker.useDirect();
    expect(element.paused).toBe(true);
    document.dispatchEvent(new Event('visibilitychange'));
    expect(element.play).not.toHaveBeenCalled();
    expect(speaker.path).toBe('direct');
  });

  it.each(['direct', 'element'])('parlando sopra si sospende, riprende e si butta (%s)', (path) => {
    const speaker = new CallSpeaker(path === 'element' ? 'element' : 'none');
    if (path === 'element') speaker.useElement();
    const audio = FakeAudio.last;
    speaker.play(pcm(), 48000);
    speaker.hold();
    expect(audio.suspend).toHaveBeenCalledTimes(1);
    audio.become('suspended');
    expect(audio.resume).not.toHaveBeenCalled(); // resta sospesa finché non lo dice il server
    speaker.resume();
    expect(audio.resume).toHaveBeenCalledTimes(1);
    audio.resume.mockClear();
    speaker.hold();
    speaker.clear();
    expect(audio.voices[0].stop).toHaveBeenCalled();
    expect(audio.resume).toHaveBeenCalledTimes(1);
    speaker.play(pcm(), 48000);
    expect(audio.voices[1].start).toHaveBeenCalledWith(0.03); // la coda riparte da adesso
  });

  it('chiusa, si ferma tutto', () => {
    const speaker = new CallSpeaker('element');
    speaker.useElement();
    speaker.play(pcm(), 48000);
    const audio = FakeAudio.last;
    const element = FakeElement.last!;
    element.play.mockClear();
    speaker.close();
    expect(audio.voices[0].stop).toHaveBeenCalled();
    expect(element.pause).toHaveBeenCalled();
    expect(element.srcObject).toBeNull();
    expect(audio.sinkDestination.stream.track.stop).toHaveBeenCalled();
    expect(audio.close).toHaveBeenCalled();
    document.dispatchEvent(new Event('visibilitychange'));
    expect(element.play).not.toHaveBeenCalled();
  });
});
