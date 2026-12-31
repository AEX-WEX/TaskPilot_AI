// Tests the chat side panel together with the real store and actions (lib/chat.ts). Only the server is fake:
// a reply stays open until the test calls `answer`, so tests can act while the AI is "thinking".

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ChatPanel } from "@/components/chat/chat-panel";
import { attachTasks } from "@/lib/chat";
import { useChatStore } from "@/stores/chat";

const nav = vi.hoisted(() => ({ path: "/today" }));
vi.mock("next/navigation", () => ({ usePathname: () => nav.path }));

const at = "2026-01-01T10:00:00Z";
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const message = (id: string, role: string, content: string) => ({ id, conversation_id: "c1", role, content, meta: {}, created_at: at });

// What the fake server has stored, what the page sent, every call made, and how to finish the open reply.
let messages: unknown[];
let sent: { content: string; task_ids: string[] }[];
let calls: string[];
let answer: (res: Response) => void;

beforeEach(() => {
  nav.path = "/today";
  messages = [];
  sent = [];
  calls = [];
  act(() => useChatStore.getState().reset());
  const conversation = () => ({ id: "c1", title: "Trip", messages, pending_approval: null, created_at: at, last_message_at: at });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = url.replace("/api/backend/v1/assistant", "");
    calls.push(`${init.method ?? "GET"} ${path}`);
    if (path.endsWith("/stop")) return json({ stopped: true });
    if (path.endsWith("/messages")) {
      sent.push(JSON.parse(String(init.body)));
      return new Promise<Response>((resolve) => (answer = resolve));
    }
    if (path === "/conversations" && init.method === "POST") return json(conversation(), 201);
    if (path === "/conversations/c1") return json(conversation());
    if (path === "/suggestions") return json({ items: [] });
    return json([]);
  }));
});
afterEach(() => vi.unstubAllGlobals());

/** Renders the panel and opens it. */
function open() {
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ChatPanel />
    </QueryClientProvider>,
  );
  act(() => useChatStore.getState().setOpen(true));
  return view;
}

const box = () => screen.getByLabelText("Message the assistant");
/** Types a message and sends it with Enter. */
function say(text: string) {
  fireEvent.change(box(), { target: { value: text } });
  fireEvent.keyDown(box(), { key: "Enter" });
}

it("loads nothing until it is opened, and stays hidden on the full chat page", async () => {
  nav.path = "/assistant";
  open();
  expect(screen.queryByRole("complementary", { name: "Chat" })).toBeNull();
  expect(calls).toEqual([]);
});

it("shows my message at once and then the reply, without repeating either", async () => {
  open();
  say("Hello there");
  expect(screen.getByText("Hello there")).toBeInTheDocument();
  expect(box()).toHaveValue("");
  await waitFor(() => expect(sent).toHaveLength(1));
  messages = [message("m1", "user", "Hello there"), message("m2", "assistant", "Hi!")];
  await act(async () => answer(json({ conversation_id: "c1", messages, pending_approval: null })));
  await screen.findByText("Hi!");
  expect(screen.getAllByText("Hello there")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Send message" })).toBeInTheDocument();
});

it("asks the server to stop, and keeps what I typed meanwhile", async () => {
  open();
  say("Long question");
  await waitFor(() => expect(sent).toHaveLength(1));
  // The box is free while waiting, so the user can already write the next message.
  fireEvent.change(box(), { target: { value: "next one" } });
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() => expect(calls).toContain("POST /conversations/c1/stop"));
  messages = [message("m1", "user", "Long question"), message("m2", "assistant", "Stopped before I finished.")];
  await act(async () => answer(json({ conversation_id: "c1", messages, pending_approval: null })));
  await screen.findByText("Stopped before I finished.");
  expect(box()).toHaveValue("next one");
});

it("gives the message and its tasks back when sending fails", async () => {
  open();
  act(() => attachTasks([{ id: "t1", title: "Paint" }]));
  say("Plan it");
  await waitFor(() => expect(sent[0]?.task_ids).toEqual(["t1"]));
  await act(async () => answer(json({ error: { code: "x", message: "Nope" } }, 500)));
  await waitFor(() => expect(box()).toHaveValue("Plan it"));
  expect(screen.getByText(/1 task attached/)).toBeInTheDocument();
});

it("attaches at most 20 tasks and sends them once", async () => {
  open();
  act(() => attachTasks(Array.from({ length: 25 }, (_, i) => ({ id: `t${i}`, title: `Task ${i}` }))));
  fireEvent.click(screen.getByRole("button", { name: "Plan these" }));
  await waitFor(() => expect(sent[0]?.task_ids).toHaveLength(20));
  expect(useChatStore.getState().attached).toEqual([]);
});

it("ignores a reply that arrives after signing out", async () => {
  open();
  say("Secret");
  await waitFor(() => expect(sent).toHaveLength(1));
  act(() => useChatStore.getState().reset());
  await act(async () => answer(json({ conversation_id: "c1", messages: [], pending_approval: null })));
  expect(useChatStore.getState()).toMatchObject({ open: false, activeId: null, sending: null, input: "" });
});

it("closes with Escape without clearing the task selection behind it", async () => {
  open();
  const behind = vi.fn((e: KeyboardEvent) => e.defaultPrevented);
  window.addEventListener("keydown", behind);
  fireEvent.keyDown(box(), { key: "Escape" });
  window.removeEventListener("keydown", behind);
  expect(behind).toHaveReturnedWith(true);
  expect(screen.queryByRole("complementary", { name: "Chat" })).toBeNull();
});
