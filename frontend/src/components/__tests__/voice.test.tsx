// Tests voice typing: the word helpers in lib/voice.ts, and the microphone button in the chat box.
// The microphone, audio classes and worker are fakes, because jsdom has none of them.

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatThread } from "@/components/chat/thread";
import { appendSpoken, applyEvents, joinWords, micError, type VoiceEvent } from "@/lib/voice";
import { useChatStore } from "@/stores/chat";

const chat = vi.hoisted(() => ({ send: vi.fn() }));
const toast = vi.hoisted(() => ({ error: vi.fn() }));
vi.mock("@/lib/chat", () => ({ useChatActions: () => ({ send: chat.send, stop: vi.fn(), decide: vi.fn() }) }));
vi.mock("sonner", () => ({ toast }));

// Short ways to write engine events.
const words = (...list: string[]) => list.map((text) => ({ text }));
const commit = (...list: string[]): VoiceEvent => ({ type: "commit", words: words(...list) });
const partial = (...list: string[]): VoiceEvent => ({ type: "partial", open: words(...list), tail: [] });

describe("spoken words", () => {
  it("keeps finished words and swaps the ones still being worked out", () => {
    let spoken = applyEvents({ done: [], open: [] }, [partial("call", "the")]);
    spoken = applyEvents(spoken, [{ type: "eou", at: 1, p: 0.2 }]);
    expect(joinWords(spoken.open)).toBe("call the");
    spoken = applyEvents(spoken, [commit("Call", "the", "bank."), partial("then")]);
    expect(joinWords([...spoken.done, ...spoken.open])).toBe("Call the bank. then");
  });

  it("puts spaces only where they belong", () => {
    expect(joinWords([{ text: "a" }, { text: "b", join: true }, { text: "c" }])).toBe("ab c");
    expect(appendSpoken("Note:", "hi")).toBe("Note: hi");
    expect(appendSpoken("Note: ", "hi")).toBe("Note: hi");
    expect(appendSpoken("", "hi")).toBe("hi");
    expect(appendSpoken("Note:", "")).toBe("Note:");
  });

  it("explains microphone problems", () => {
    expect(micError(new DOMException("", "NotAllowedError"))).toMatch(/blocked/);
    expect(micError(new DOMException("", "NotFoundError"))).toMatch(/No microphone/);
  });
});

describe("the microphone button", () => {
  const stopTrack = vi.fn();
  const getUserMedia = vi.fn();
  // `posted` holds what the page sent to the worker. `hear` sends one piece of sound, as mic.js would.
  let posted: { type: string; id: number; lang?: string }[];
  let hear: () => void;
  const target = new EventTarget();
  // Answers as the worker, for the latest recording.
  const reply = (data: object) => act(async () => void target.dispatchEvent(new MessageEvent("message", { data: { id: posted.at(-1)!.id, ...data } })));

  beforeEach(() => {
    posted = [];
    localStorage.clear();
    act(() => useChatStore.getState().reset());
    getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] });
    vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { mediaDevices: { getUserMedia } }));
    vi.stubGlobal("Worker", class {
      addEventListener = target.addEventListener.bind(target);
      removeEventListener = target.removeEventListener.bind(target);
      postMessage = (m: (typeof posted)[number]) => void posted.push(m);
    });
    vi.stubGlobal("AudioContext", class {
      state = "running";
      audioWorklet = { addModule: async () => {} };
      createMediaStreamSource = () => ({ connect: () => {} });
      close = async () => {};
    });
    vi.stubGlobal("AudioWorkletNode", class {
      port: { onmessage?: (e: { data: Float32Array }) => void } = {};
      constructor() {
        hear = () => this.port.onmessage?.({ data: new Float32Array(640).fill(0.1) });
      }
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: [] }))));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ChatThread />
      </QueryClientProvider>,
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  const box = () => screen.getByLabelText<HTMLTextAreaElement>("Message the assistant");
  /** Clicks the button and goes through the whole start, until the box says it is listening. */
  async function listen() {
    fireEvent.click(screen.getByRole("button", { name: "Speak instead of typing" }));
    await reply({ type: "ready" });
    await waitFor(() => expect(getUserMedia).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByText(/^Listening\. Click/)).toBeNull(); // not before sound arrives
    act(() => hear());
    await screen.findByText(/^Listening\. Click/);
  }

  it("adds spoken words after the typed ones and waits for you to send", async () => {
    fireEvent.change(screen.getByLabelText("Voice language"), { target: { value: "hi" } });
    fireEvent.change(box(), { target: { value: "Note:" } });
    await listen();
    expect(posted[0]).toMatchObject({ type: "start", lang: "hi" });
    expect(posted[1].type).toBe("audio");
    await reply({ type: "events", events: [partial("कल", "gym")] });
    expect(box().value).toBe("Note: कल gym");
    fireEvent.click(screen.getByRole("button", { name: "Stop voice typing" }));
    expect(stopTrack).toHaveBeenCalled();
    await reply({ type: "events", events: [commit("कल", "gym", "जाना है.")] });
    await reply({ type: "stopped" });
    expect(box().value).toBe("Note: कल gym जाना है.");
    expect(chat.send).not.toHaveBeenCalled();
  });

  it("sends the last words too when Enter is pressed while listening", async () => {
    await listen();
    await reply({ type: "events", events: [partial("call")] });
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(chat.send).not.toHaveBeenCalled();
    await reply({ type: "events", events: [commit("Call", "mom.")] });
    await reply({ type: "stopped" });
    await waitFor(() => expect(chat.send).toHaveBeenCalledWith("Call mom.", false));
    expect(chat.send).toHaveBeenCalledTimes(1);
  });

  it("stops listening when the text is edited by hand", async () => {
    await listen();
    await reply({ type: "events", events: [partial("call")] });
    fireEvent.change(box(), { target: { value: "call Ravi" } });
    expect(posted.at(-1)!.type).toBe("cancel");
    // Words that arrive after the cancel must be ignored.
    await reply({ type: "events", events: [commit("Something else")] });
    expect(box().value).toBe("call Ravi");
    expect(stopTrack).toHaveBeenCalled();
  });

  it("says why when the microphone or the download fails", async () => {
    getUserMedia.mockRejectedValueOnce(new DOMException("", "NotAllowedError"));
    fireEvent.click(screen.getByRole("button", { name: "Speak instead of typing" }));
    await reply({ type: "ready" });
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith(expect.stringMatching(/blocked/)));
    fireEvent.click(await screen.findByRole("button", { name: "Speak instead of typing" }));
    await reply({ type: "error", code: "download", text: "" });
    expect(toast.error).toHaveBeenLastCalledWith(expect.stringMatching(/could not be downloaded/));
    expect(screen.getByRole("button", { name: "Speak instead of typing" })).toBeEnabled();
  });
});
