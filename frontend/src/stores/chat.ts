"use client";

import { create } from "zustand";

export interface AttachedTask {
  id: string;
  title: string;
}

export interface SendingMessage {
  key: number;
  /** null while a brand-new conversation is still being created. */
  conversationId: string | null;
  content: string;
  tasks: AttachedTask[];
  /** User messages already in the conversation, so the preview goes away once the real one loads. */
  userMessagesBefore: number;
  stopping: boolean;
}

interface ChatState {
  open: boolean;
  activeId: string | null;
  input: string;
  pasted: boolean;
  attached: AttachedTask[];
  sending: SendingMessage | null;
  deciding: boolean;
  /** Changes whenever the message box should take focus. */
  focusTick: number;

  setOpen: (open: boolean) => void;
  setInput: (input: string) => void;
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
  setInput: (input) => set((s) => ({ input, pasted: !!input && s.pasted })),
  show: (conversationId) => set((s) => ({ activeId: conversationId, attached: [], focusTick: s.focusTick + 1 })),
  // A selection starts its own conversation, so it never lands in one that is waiting for approval.
  attach: (tasks) => set((s) => ({ open: true, activeId: null, attached: tasks, focusTick: s.focusTick + 1 })),
  detach: () => set({ attached: [] }),
  reset: () => set(initial),
}));
