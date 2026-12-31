// Speech recognition worker around TinyASR's WebAssembly build. Based on the TinyASR demo (Apache-2.0).
// In:  {type:"start", id, lang} {type:"audio", id, pcm} {type:"stop", id} {type:"cancel", id}
// Out: {type:"progress", id, got, total} {type:"ready", id} {type:"events", id, events} {type:"stopped", id}
//      {type:"error", id, code, text}
const COMMIT = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"; // same as src/app/voice-model/[lang]/route.ts
const MODELS = {
  en: { size: 33400935, sha256: "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53" },
  hi: { size: 31845599, sha256: "5f537351717b1770462a9d5b5c073e02a8f861b7610afcf517f7b7127cff3840" },
};
const CACHE = "taskpilot-voice-" + COMMIT.slice(0, 7);
const GREEDY = 1;
const LOW_CPU = 1; // fewer live refreshes, so it keeps up on a laptop running on battery

let engine = null; // promise of the WebAssembly exports
let vad = null;
const loaded = {}; // lang -> promise of a model pointer
let current = 0; // id of the recording that owns the session
let session = 0;

const fail = (code, text) => Object.assign(new Error(text), { code });
const bytes = (x) => new Uint8Array(x.memory.buffer);

function put(x, data) {
  const p = x.tinyasr_alloc(data.length);
  bytes(x).set(data, p);
  return p;
}
function text(x, p) {
  if (!p) return "";
  const m = bytes(x);
  let end = p;
  while (m[end]) end++;
  return new TextDecoder().decode(m.slice(p, end));
}
async function gunzip(buf) {
  const b = new Uint8Array(buf);
  if (b[0] !== 0x1f || b[1] !== 0x8b) return b;
  return new Uint8Array(await new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
}
async function local(name) {
  const r = await fetch(new URL(name, self.location.href));
  if (!r.ok) throw fail("engine", `${name}: ${r.status}`);
  const buf = await r.arrayBuffer();
  if (!buf.byteLength) throw fail("blocked", `${name} arrived empty`);
  return buf;
}

function getEngine() {
  engine ??= (async () => {
    const [relaxed, vadFile] = await Promise.all([local("tinyasr-relaxed.wasm"), local("silero_vad.dat")]);
    vad = await gunzip(vadFile);
    // The relaxed build is faster but not every browser can run it.
    const wasm = WebAssembly.validate(relaxed) ? relaxed : await local("tinyasr.wasm");
    const { instance } = await WebAssembly.instantiate(wasm, { env: { now: () => performance.now() / 1000 } });
    return instance.exports;
  })().catch((e) => {
    engine = null;
    throw e;
  });
  return engine;
}

async function matches(buf, sha256) {
  const hash = await crypto.subtle.digest("SHA-256", buf);
  return [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join("") === sha256;
}

async function modelFile(lang) {
  const model = MODELS[lang];
  const url = new URL("/voice-model/" + lang, self.location.href).href;
  const cache = await caches.open(CACHE).catch(() => null);
  const hit = await cache?.match(url);
  if (hit) {
    const buf = await hit.arrayBuffer();
    if (await matches(buf, model.sha256)) return buf;
    await cache.delete(url);
  }
  let buf;
  try {
    const r = await fetch(url, { credentials: "omit", cache: "no-store" });
    if (!r.ok) throw new Error(String(r.status));
    const reader = r.body.getReader();
    const parts = [];
    let got = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parts.push(value);
      got += value.length;
      postMessage({ type: "progress", id: current, got, total: model.size });
    }
    buf = await new Blob(parts).arrayBuffer();
  } catch (e) {
    throw fail("download", String(e));
  }
  if (!(await matches(buf, model.sha256))) throw fail("download", "The downloaded file is damaged");
  await cache?.put(url, new Response(buf)).catch(() => {}); // no room left: it is downloaded again next time
  return buf;
}

function getModel(lang) {
  loaded[lang] ??= (async () => {
    const [x, file] = await Promise.all([getEngine(), modelFile(lang)]);
    const data = await gunzip(file);
    const a = put(x, data);
    const v = put(x, vad);
    const err = put(x, new Uint8Array(256));
    const model = x.tinyasr_load(a, data.length, v, vad.length, err, 256);
    const why = text(x, err);
    x.tinyasr_dealloc(a, data.length);
    x.tinyasr_dealloc(v, vad.length);
    x.tinyasr_dealloc(err, 256);
    if (!model) throw fail("engine", why || "The voice model could not be loaded");
    return model;
  })().catch((e) => {
    delete loaded[lang];
    throw e;
  });
  return loaded[lang];
}

function endSession(x) {
  if (session) x.tinyasr_session_free(session);
  session = 0;
}

// Messages run one after another, so audio that arrives while a model loads waits for its session.
let queue = Promise.resolve();
onmessage = ({ data: m }) => {
  if (m.type === "start") current = m.id;
  if (m.type === "cancel" && current === m.id) current = 0;
  queue = queue.then(() => handle(m)).catch((e) => {
    if (m.id === current) current = 0;
    postMessage({ type: "error", id: m.id, code: e.code || "engine", text: String(e.message || e) });
  });
};

async function handle(m) {
  if (m.type === "cancel") {
    if (engine && !current) endSession(await getEngine());
    return;
  }
  if (m.id !== current) return;
  const x = await getEngine();
  if (m.type === "start") {
    const model = await getModel(m.lang);
    endSession(x);
    if (m.id !== current) return;
    const lang = put(x, new TextEncoder().encode(m.lang + "\0"));
    const err = put(x, new Uint8Array(512));
    session = x.tinyasr_session_new(model, lang, x.tinyasr_clock(), GREEDY, LOW_CPU, err, 512);
    const why = text(x, err);
    x.tinyasr_dealloc(lang, m.lang.length + 1);
    x.tinyasr_dealloc(err, 512);
    if (!session) throw fail("engine", why || "Voice typing could not start");
    postMessage({ type: "ready", id: m.id });
  } else if (m.type === "audio" && session) {
    const p = x.tinyasr_alloc(m.pcm.length * 4);
    new Float32Array(x.memory.buffer, p, m.pcm.length).set(m.pcm);
    const events = JSON.parse(text(x, x.tinyasr_session_push(session, p, m.pcm.length)) || "[]");
    x.tinyasr_dealloc(p, m.pcm.length * 4);
    if (events.length) postMessage({ type: "events", id: m.id, events });
  } else if (m.type === "stop") {
    const events = session ? JSON.parse(text(x, x.tinyasr_session_finish(session)) || "[]") : [];
    endSession(x);
    current = 0;
    postMessage({ type: "events", id: m.id, events });
    postMessage({ type: "stopped", id: m.id });
  }
}
