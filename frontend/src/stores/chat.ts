"use client";

/**
 * Chat state that is not saved on the server: what is open, being typed, attached or sent.
 * The messages themselves are in the TanStack Query cache. The actions that call the API are in lib/chat.ts.
 * AppShell calls `reset` on sign-out, so nothing is left for the next user.
 */
import { create } from "zustand";

/** A task picked in a list to talk about; the server loads the rest by id. */
export interface AttachedTask {
  id: string;
  title: string;
}

/** The message being answered now. The thread shows it at once, before the server has saved it. */
export interface SendingMessage {
  /** Unique per message, see lib/chat.ts. */
  key: number;
  /** null while a brand-new conversation is still being created. */
  conversationId: string | null;
  content: string;
  tasks: AttachedTask[];
  /** User messages already in the conversation, so the preview goes away once the real one loads. */
  userMessagesBefore: number;
  /** The user pressed Stop and the server has not finished yet. */
  stopping: boolean;
}

interface ChatState {
  /** Side panel open. The full page at /assistant ignores this. */
  open: boolean;
  /** The conversation on screen; null = a new one that does not exist yet. */
  activeId: string | null;
  input: string;
  /** Some of the text was pasted. The server uses this to keep the original text with the tasks it creates. */
  pasted: boolean;
  attached: AttachedTask[];
  sending: SendingMessage | null;
  /** An approve or reject is on its way. */
  deciding: boolean;
  /** Changes whenever the message box should take focus. */
  focusTick: number;

  setOpen: (open: boolean) => void;
  setInput: (input: string) => void;
  /** Switches to a conversation, or to a new chat with null. */
  show: (conversationId: string | null) => void;
  attach: (tasks: AttachedTask[]) => void;
  detach: () => void;
  reset: () => void;
}

const initial = {
  open: false,
  activeId: null,
  input: "",
  pasted: false,
  attached: [],
  sending: null,
  deciding: false,
  focusTick: 0,
};

/** One chat shared by the side panel and the full page, so it survives moving between pages. */
export const useChatStore = create<ChatState>((set) => ({
  ...initial,
  setOpen: (open) => set((s) => ({ open, focusTick: open ? s.focusTick + 1 : s.focusTick })),
  // An emptied box forgets that something was pasted.
  setInput: (input) => set((s) => ({ input, pasted: !!input && s.pasted })),
  show: (conversationId) => set((s) => ({ activeId: conversationId, attached: [], focusTick: s.focusTick + 1 })),
  // A selection starts its own conversation, so it never lands in one that is waiting for approval.
  attach: (tasks) => set((s) => ({ open: true, activeId: null, attached: tasks, focusTick: s.focusTick + 1 })),
  detach: () => set({ attached: [] }),
  reset: () => set(initial),
}));
