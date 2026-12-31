// Turns microphone sound into 16 kHz mono pieces of 40 ms. Based on the TinyASR demo (Apache-2.0).
class Mic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.pos = 0;
    this.lastRaw = 0;
    this.lastSmooth = 0;
    this.out = [];
  }

  process(inputs) {
    const c = inputs[0][0];
    if (!c) return true;
    const n = c.length;
    const x = new Float32Array(n);
    for (let j = 0; j < n; j++) {
      const before = j > 0 ? c[j - 1] : this.lastRaw;
      const after = j + 1 < n ? c[j + 1] : c[j];
      x[j] = this.ratio >= 2 ? (before + c[j] + after) / 3 : c[j];
    }
    let t = this.pos;
    while (t < n - 1) {
      const k = Math.floor(t);
      const a = k < 0 ? this.lastSmooth : x[k];
      this.out.push(a + (x[k + 1] - a) * (t - k));
      t += this.ratio;
    }
    this.pos = t - n;
    this.lastRaw = c[n - 1];
    this.lastSmooth = x[n - 1];
    if (this.out.length >= 640) {
      const piece = Float32Array.from(this.out);
      this.out = [];
      this.port.postMessage(piece, [piece.buffer]);
    }
    return true;
  }
}
registerProcessor("mic", Mic);
