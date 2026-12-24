import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CallSpeaker, openMicrophone } from './callAudio';

class FakeAudio extends EventTarget {
  static last: FakeAudio;
  state = 'running';
  readonly audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) };
  readonly destination = {};
  readonly resume = vi.fn(async () => {});
  readonly suspend = vi.fn(async () => {});
  readonly close = vi.fn(async () => {});
  constructor() {
    super();
    FakeAudio.last = this;
  }
  createMediaStreamSource = () => ({ connect: vi.fn() });
  become(state: string) {
    this.state = state;
    this.dispatchEvent(new Event('statechange'));
  }
}

class FakeTrack extends EventTarget {
  enabled = true;
  stop = vi.fn();
}

describe('l\'audio di una chiamata', () => {
  const track = new FakeTrack();

  beforeEach(() => {
    vi.stubGlobal('AudioContext', FakeAudio);
    vi.stubGlobal('AudioWorkletNode', class { port = {}; connect = vi.fn(); });
    const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(stream) } }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it('dopo una telefonata il microfono riparte, e chiuso non riparte più', async () => {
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

  it('un microfono staccato lo dice', async () => {
    const lost = vi.fn();
    await openMicrophone(() => {}, lost);
    track.dispatchEvent(new Event('ended'));
    expect(lost).toHaveBeenCalledTimes(1);
  });

  it('la voce sospesa perché l\'utente parla resta sospesa finché non lo dice il server', () => {
    const speaker = new CallSpeaker();
    const audio = FakeAudio.last;
    speaker.hold();
    audio.become('suspended');
    expect(audio.resume).not.toHaveBeenCalled();
    speaker.resume();
    audio.resume.mockClear();
    audio.become('interrupted');
    expect(audio.resume).toHaveBeenCalledTimes(1);
  });
});
