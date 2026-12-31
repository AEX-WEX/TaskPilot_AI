// Turns microphone sound into 16 kHz mono pieces of 40 ms. Based on the TinyASR demo (Apache-2.0).
// Runs on the browser's audio thread as an AudioWorklet and is loaded by src/lib/voice.ts, which passes the
// pieces on to worker.js. Served as it is, without a build step, so use plain JavaScript only.
class Mic extends AudioWorkletProcessor {
  constructor() {
    super();
    // Input samples per output sample, e.g. 3 for a 48 kHz microphone.
    this.ratio = sampleRate / 16000;
    // The position and last samples carry over, so there is no click where two calls meet.
    this.pos = 0;
    this.lastRaw = 0;
    this.lastSmooth = 0;
    this.out = [];
  }

  // Called by the browser with a small piece of sound each time. Returning true keeps the processor alive.
  process(inputs) {
    const c = inputs[0][0];
    // No microphone connected yet, or it is being switched.
    if (!c) return true;
    const n = c.length;
    const x = new Float32Array(n);
    // Average neighbouring samples first. Otherwise high tones would turn into noise when samples are dropped.
    for (let j = 0; j < n; j++) {
      const before = j > 0 ? c[j - 1] : this.lastRaw;
      const after = j + 1 < n ? c[j + 1] : c[j];
      x[j] = this.ratio >= 2 ? (before + c[j] + after) / 3 : c[j];
    }
    // Pick samples at the new rate, blending the two nearest ones. A position below 0 lies before this piece.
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
    // 640 samples at 16 kHz = 40 ms.
    if (this.out.length >= 640) {
      const piece = Float32Array.from(this.out);
      this.out = [];
      this.port.postMessage(piece, [piece.buffer]);
    }
    return true;
  }
}
registerProcessor("mic", Mic);
