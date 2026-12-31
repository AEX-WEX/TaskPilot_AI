# Voice typing

Speech recognition for the chat box. It runs in the browser; audio never leaves the device.

- `tinyasr.wasm`, `tinyasr-relaxed.wasm`: [TinyASR](https://github.com/dkaraush/tinyasr) at commit
  `c2e03f26442ab2e4b9e14c3919a85eede2f86d84`, unchanged (Apache-2.0, see `LICENSE`).
- `silero_vad.dat`: [Silero VAD](https://github.com/snakers4/silero-vad) (MIT), `models/silero_vad.onnx.gz` from the same commit.
  Renamed because download managers grab files ending in `.gz`.
- `worker.js`, `mic.js`: based on the TinyASR demo page (Apache-2.0), changed for TaskPilot.

The language models (about 32 MB each) are not in this repository. `worker.js` downloads one from that same commit
(through `src/app/voice-model`) the first time a language is used, checks its SHA-256 and keeps it in the browser's cache.
