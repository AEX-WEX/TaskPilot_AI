"use client";

import * as React from "react";

/**
 * Voice typing: the microphone goes to a worker that turns speech into text inside the browser (public/voice).
 * No sound is sent to a server. Used by the chat message box through `useVoice`.
 *
 * Flow: start -> the worker loads the model ("ready") -> the microphone opens -> mic.js cuts the sound into
 * pieces -> the worker answers with "events" -> stop -> the last words arrive -> "stopped".
 */

export type VoiceLang = "en" | "hi";
export const VOICE_LANGS: { value: VoiceLang; label: string }[] = [
  { value: "en", label: "English" },
  { value: "hi", label: "Hindi + English" },
];

export interface VoiceWord {
  text: string;
  /** Written straight after the word before it, without a space. */
  join?: boolean;
}
/** What the speech engine reports: finished words ("commit"), a corrected full text ("replace") or a live guess. */
export type VoiceEvent =
  | { type: "commit" | "replace"; words: VoiceWord[] }
  | { type: "partial"; open: VoiceWord[]; tail: VoiceWord[] }
  /** A pause: says how likely the sentence has ended. Not used. */
  | { type: "eou"; at: number; p: number };

/** Finished words, and the latest ones that may still change. */
export interface Spoken {
  done: VoiceWord[];
  open: VoiceWord[];
}

// Messages from public/voice/worker.js. `id` tells which recording a message belongs to.
type WorkerMessage = { id: number } & (
  | { type: "progress"; got: number; total: number }
  | { type: "ready" }
  | { type: "events"; events: VoiceEvent[] }
  | { type: "stopped" }
  | { type: "error"; code: string; text: string }
);

/** Joins words with spaces, except where a word attaches to the one before or a line break is there already. */
export function joinWords(words: VoiceWord[]): string {
  return words.reduce((out, w) => out + (out && !w.join && !out.endsWith("\n") && !w.text.startsWith("\n") ? " " : "") + w.text, "");
}

/** Applies engine events in order. A live guess replaces the previous guess; finished words end it. */
export function applyEvents({ done, open }: Spoken, events: VoiceEvent[]): Spoken {
  for (const e of events) {
    if (e.type === "partial") open = [...e.open, ...e.tail];
    else if (e.type === "commit" || e.type === "replace") {
      done = e.type === "replace" ? e.words : [...done, ...e.words];
      open = [];
    }
  }
  return { done, open };
}

/** Puts spoken text after what was already typed. */
export function appendSpoken(typed: string, spoken: string): string {
  return !spoken ? typed : !typed || /\s$/.test(typed) ? typed + spoken : `${typed} ${spoken}`;
}

/** Turns a getUserMedia error into advice the user can act on. */
export function micError(error: unknown): string {
  const name = error instanceof Error || error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return "The microphone is blocked. Allow it in the address bar, then try again.";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "No microphone was found.";
  if (name === "NotReadableError") return "Another app is using the microphone.";
  return "The microphone could not start.";
}

/** Text for the error codes sent by the worker: "blocked", "download" or "engine". */
function workerError(code: string): string {
  if (code === "blocked") return "A download manager or browser extension took a voice file. Turn it off for this site and try again.";
  return code === "download"
    ? "The voice model could not be downloaded. Check your internet connection and try again."
    : "Voice typing could not start in this browser. Try the latest Chrome or Edge.";
}

interface Mic {
  stream: MediaStream | null;
  context: AudioContext;
  node: AudioWorkletNode | null;
}

/** Opens the microphone and calls `onPiece` for every piece of 16 kHz sound. Closes everything if a step fails. */
async function openMic(onPiece: (pcm: Float32Array) => void): Promise<Mic> {
  const mic: Mic = { stream: null, context: new AudioContext(), node: null };
  try {
    // Everything is ready before the microphone opens, so the first words are not cut off.
    await mic.context.audioWorklet.addModule("/voice/mic.js");
    mic.node = new AudioWorkletNode(mic.context, "mic");
    mic.node.port.onmessage = (e: MessageEvent<Float32Array>) => onPiece(e.data);
    // Browsers may start audio paused.
    if (mic.context.state === "suspended") await mic.context.resume();
    await connect(mic, true);
    return mic;
  } catch (e) {
    closeMic(mic);
    throw e;
  }
}

/** The model was trained on unprocessed sound, so the browser's own clean-up is off unless the microphone needs it. */
async function connect(mic: Mic, raw: boolean) {
  mic.stream = await navigator.mediaDevices.getUserMedia({
    audio: raw ? { echoCancellation: false, noiseSuppression: false, autoGainControl: false } : true,
  });
  // The recording may have been stopped while the permission question was open.
  if (mic.node && mic.context.state !== "closed") mic.context.createMediaStreamSource(mic.stream).connect(mic.node);
}

/** Releases the microphone, which also turns off the browser's recording sign. Safe to call twice. */
function closeMic(mic: Mic) {
  mic.stream?.getTracks().forEach((t) => t.stop());
  if (mic.context.state !== "closed") void mic.context.close().catch(() => {});
}

// One worker for the whole page. It is kept after a recording, so the model is loaded only once.
let shared: Worker | null = null;
let lastId = 0;
/** The shared worker, created on first use. */
function getWorker(): Worker {
  shared ??= new Worker("/voice/worker.js");
  return shared;
}

const LANG_KEY = "taskpilot.voice";
// Loudest sample of a microphone that gives no signal at all. Even a quiet room is louder than this.
const SILENT = 0.001;
const NO_SOUND = "No sound from the microphone. It may be muted, or a different one is selected.";

export type VoiceStatus = "idle" | "loading" | "listening" | "finishing";

/** One press of the microphone button, from start until the text is final. */
interface Recording {
  id: number;
  /** null while loading, and again after stop. */
  mic: Mic | null;
  spoken: Spoken;
  text: string;
  /** Set once by `end`. Late messages and callbacks check it and do nothing. */
  closed: boolean;
  /** Removes the worker listeners of this recording. */
  detach: () => void;
  /** Resolves with the full text; `finish` resolves it. */
  finished: Promise<string>;
  finish: (text: string) => void;
}

/**
 * Voice typing for a text box. `onText` gets everything said in this recording so far, each time it changes.
 * `onError` gets a message for the user. `progress` is the model download in percent, or null.
 */
export function useVoice({ onText, onError }: { onText: (spoken: string) => void; onError: (message: string) => void }) {
  const [status, setStatus] = React.useState<VoiceStatus>("idle");
  const [progress, setProgress] = React.useState<number | null>(null);
  const [lang, setLangState] = React.useState<VoiceLang>("en");
  const active = React.useRef<Recording | null>(null);
  // Always the newest callbacks, so `start` does not change on every render of the caller.
  const handlers = React.useRef({ onText, onError });

  React.useEffect(() => {
    handlers.current = { onText, onError };
  });

  React.useEffect(() => {
    try {
      const saved = localStorage.getItem(LANG_KEY);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- read after hydration, storage is browser only
      if (saved === "en" || saved === "hi") setLangState(saved);
    } catch {}
  }, []);

  const setLang = React.useCallback((next: VoiceLang) => {
    setLangState(next);
    try {
      localStorage.setItem(LANG_KEY, next);
    } catch {}
  }, []);

  // The single place where a recording ends, whether it finished, failed or was cancelled.
  const end = React.useCallback((rec: Recording) => {
    if (rec.closed) return;
    rec.closed = true;
    rec.detach();
    if (rec.mic) closeMic(rec.mic);
    if (active.current === rec) {
      active.current = null;
      setStatus("idle");
      setProgress(null);
    }
    rec.finish(rec.text);
  }, []);

  /** Stops at once and keeps the text as it is. */
  const cancel = React.useCallback(() => {
    const rec = active.current;
    if (!rec) return;
    shared?.postMessage({ type: "cancel", id: rec.id });
    end(rec);
  }, [end]);

  /** Stops listening and resolves with everything that was said once the last words are ready. */
  const stop = React.useCallback((): Promise<string> => {
    const rec = active.current;
    if (!rec) return Promise.resolve("");
    if (!rec.mic) {
      cancel(); // still loading: nothing was recorded
      return rec.finished;
    }
    closeMic(rec.mic);
    rec.mic = null;
    setStatus("finishing");
    getWorker().postMessage({ type: "stop", id: rec.id });
    return rec.finished;
  }, [cancel]);

  // Loads the model and then listens. Does nothing if a recording is already running.
  const start = React.useCallback(async () => {
    if (active.current) return;
    // Browsers offer the microphone only on https pages and on localhost.
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === "undefined") {
      handlers.current.onError("Voice typing needs a secure page. Open TaskPilot at http://localhost:3000.");
      return;
    }
    const worker = getWorker();
    let finish: (text: string) => void = () => {};
    const finished = new Promise<string>((resolve) => (finish = resolve));
    const rec: Recording = { id: ++lastId, mic: null, spoken: { done: [], open: [] }, text: "", closed: false, detach: () => {}, finished, finish };
    active.current = rec;
    setStatus("loading");

    const failWith = (message: string) => {
      if (rec.closed) return;
      worker.postMessage({ type: "cancel", id: rec.id });
      end(rec);
      handlers.current.onError(message);
    };

    // Loudest sample so far, samples since the microphone (re)opened, and whether browser processing is off.
    let peak = 0;
    let heard = 0;
    let raw = true;
    let started = false;
    const onPiece = (pcm: Float32Array) => {
      if (rec.closed || !rec.mic) return;
      // The first piece shows that the microphone is running, even if it is still silent.
      if (!started) {
        started = true;
        setProgress(null);
        setStatus("listening");
      }
      heard += pcm.length;
      // Once real sound was heard there is no need to measure any more.
      if (peak < SILENT) for (const v of pcm) peak = Math.max(peak, Math.abs(v));
      // 16000 samples are one second: wait 2 s on the first try and 15 s on the second.
      if (peak < SILENT && heard >= (raw ? 2 : 15) * 16000) {
        if (!raw) return failWith(NO_SOUND);
        // Two seconds of nothing at all: some microphones only work with the browser's own processing switched on.
        // With noise removal it can also just mean that nobody has spoken yet, so wait much longer the second time.
        raw = false;
        heard = 0;
        const old = rec.mic;
        // A new object marks this attempt, so a stop during `connect` can be noticed below.
        const next: Mic = { ...old, stream: null };
        rec.mic = next;
        old.stream?.getTracks().forEach((t) => t.stop());
        connect(next, false).then(
          () => rec.mic !== next && closeMic(next),
          (e) => failWith(micError(e)),
        );
      }
      // The buffer is handed over, not copied, so `pcm` can't be used after this line.
      worker.postMessage({ type: "audio", id: rec.id, pcm }, [pcm.buffer]);
    };

    const onMessage = ({ data: m }: MessageEvent<WorkerMessage>) => {
      if (m.id !== rec.id || rec.closed) return;
      if (m.type === "progress") setProgress(Math.min(100, Math.round((100 * m.got) / m.total)));
      else if (m.type === "ready") {
        // The microphone opens only once the model is ready, so no words are lost.
        openMic(onPiece).then(
          (mic) => {
            if (rec.closed) return closeMic(mic);
            rec.mic = mic;
            // "Listening" shows once sound really arrives, see onPiece.
            setTimeout(() => !started && rec.mic && failWith(NO_SOUND), 10_000);
          },
          (e) => failWith(micError(e)),
        );
      } else if (m.type === "events") {
        // "events" can still arrive after stop, with the last words.
        rec.spoken = applyEvents(rec.spoken, m.events);
        const text = joinWords([...rec.spoken.done, ...rec.spoken.open]);
        if (text !== rec.text) {
          rec.text = text;
          handlers.current.onText(text);
        }
      } else if (m.type === "stopped") end(rec);
      else failWith(workerError(m.code));
    };
    // The worker itself broke: forget it, so the next try starts a new one.
    const onCrash = () => {
      shared = null;
      failWith(workerError("engine"));
    };
    worker.addEventListener("message", onMessage);
    worker.addEventListener("error", onCrash);
    rec.detach = () => {
      worker.removeEventListener("message", onMessage);
      worker.removeEventListener("error", onCrash);
    };
    worker.postMessage({ type: "start", id: rec.id, lang });
  }, [end, lang]);

  // Release the microphone when the component goes away.
  React.useEffect(() => cancel, [cancel]);

  return { status, progress, lang, setLang, start, stop, cancel };
}
