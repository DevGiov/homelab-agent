// Il microfono di una chiamata, nel thread audio del browser: mono a 16 kHz, 16 bit, a pezzi di 64 ms. Ogni campione in uscita è
// la media di quelli in entrata che copre: basta per la voce, e toglie le frequenze che a 16 kHz diventerebbero rumore.
const RATE = 16000;
const CHUNK = 1024;

class Microphone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE;
    this.phase = this.sum = this.count = this.at = 0;
    this.chunk = new Int16Array(CHUNK);
  }

  process([input]) {
    for (const x of input[0] ?? []) {
      this.sum += x;
      this.count += 1;
      this.phase += 1;
      if (this.phase < this.step) continue;
      this.chunk[this.at++] = Math.max(-1, Math.min(1, this.sum / this.count)) * 0x7fff;
      this.phase -= this.step;
      this.sum = this.count = 0;
      if (this.at === CHUNK) {
        this.port.postMessage(this.chunk.buffer, [this.chunk.buffer]);
        this.chunk = new Int16Array(CHUNK);
        this.at = 0;
      }
    }
    return true;
  }
}

registerProcessor('microphone', Microphone);
