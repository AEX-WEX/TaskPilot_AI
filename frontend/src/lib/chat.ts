"use client";

/**
 * Chat actions: send a message, stop the reply, ask from another page, approve or reject a plan.
 *
 * Shared state is in stores/chat.ts and the messages are in the TanStack Query cache under
 * ["conversation", id]. The chat thread, dashboard, command palette and assistant page all use these actions.
 * Only one message can be in progress at a time, across all conversations.
 */
import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useRefreshTasks } from "@/lib/hooks";
import type { ConversationDetailOut, MessageSendOut } from "@/lib/types";
import { useChatStore, type AttachedTask, type SendingMessage } from "@/stores/chat";

/** Same limit as the API. */
export const MAX_ATTACHED_TASKS = 20;

// Gives every sent message its own number, so a late reply can be matched to the message it belongs to.
let lastKey = 0;

/** Sent with each message, so the server reads words like "tomorrow" in the user's timezone. */
function browserTimezone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

/** True when the user can see this conversation now, in the side panel or on the full page. */
function isOnScreen(conversationId: string): boolean {
  const s = useChatStore.getState();
  return s.activeId === conversationId && (s.open || window.location.pathname === "/assistant");
}

/** Opens a new chat about the given tasks (the bulk action in task lists). Only id and title are kept. */
export function attachTasks(tasks: AttachedTask[]) {
  if (tasks.length > MAX_ATTACHED_TASKS) {
    toast.message(`Chat can use ${MAX_ATTACHED_TASKS} tasks at a time, so I attached the first ${MAX_ATTACHED_TASKS}.`);
  }
  useChatStore.getState().attach(tasks.slice(0, MAX_ATTACHED_TASKS).map(({ id, title }) => ({ id, title })));
}

/** Returns `send`, `stop`, `ask` and `decide`. They stay the same between renders. */
export function useChatActions() {
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  // useRefreshTasks returns a new function each render; keep the actions stable.
  const refreshRef = React.useRef(refresh);
  React.useEffect(() => {
    refreshRef.current = refresh;
  });

  return React.useMemo(() => {
    const store = useChatStore;
    // Updates the message in progress. Does nothing if another message (or sign-out) has replaced it.
    const patchSending = (current: SendingMessage, patch: Partial<SendingMessage>) => {
      if (store.getState().sending !== current) return current;
      const next = { ...current, ...patch };
      store.setState({ sending: next });
      return next;
    };

    /** Adds the new messages to the cached conversation, without waiting for a refetch. */
    async function applyReply(conversationId: string, res: MessageSendOut) {
      // A fetch started before the reply would overwrite it with older messages.
      await qc.cancelQueries({ queryKey: ["conversation", conversationId] });
      qc.setQueryData<ConversationDetailOut>(["conversation", conversationId], (prev) => {
        if (!prev) return prev;
        // Skip messages that are already there, in case a refetch brought them first.
        const seen = new Set(prev.messages.map((m) => m.id));
        return {
          ...prev,
          messages: [...prev.messages, ...res.messages.filter((m) => !seen.has(m.id))],
          pending_approval: res.pending_approval,
        };
      });
    }

    /** Refetches the chat and everything that shows tasks, because a reply may have changed tasks. */
    function reload(conversationId: string | null) {
      if (conversationId) void qc.invalidateQueries({ queryKey: ["conversation", conversationId] });
      void qc.invalidateQueries({ queryKey: ["conversations"] });
      refreshRef.current();
    }

    /**
     * Sends a message, creating the conversation first if there is none. The request stays open until the AI
     * has answered. `pasted` tells the server that the text was pasted rather than typed.
     */
    async function send(content: string, pasted = false) {
      const { sending: busy, activeId, attached } = store.getState();
      if (!content.trim() || busy) return;
      const cached = activeId ? qc.getQueryData<ConversationDetailOut>(["conversation", activeId]) : undefined;
      const key = ++lastKey;
      const mine: SendingMessage = {
        key,
        conversationId: activeId,
        content,
        tasks: attached,
        userMessagesBefore: cached?.messages.filter((m) => m.role === "user").length ?? 0,
        stopping: false,
      };
      // Clear the box only if it holds this message; a suggestion chip must not delete a half-typed text.
      store.setState((s) => ({ sending: mine, attached: [], ...(s.input === content ? { input: "", pasted: false } : {}) }));
      // Signing out resets the store; a reply arriving later must then be ignored.
      const stillMine = () => store.getState().sending?.key === key;

      let conversationId = activeId;
      try {
        if (!conversationId) {
          const conversation = await api.post<ConversationDetailOut>("/assistant/conversations", {});
          // Signed out while waiting: leave the store alone.
          if (!stillMine()) return;
          conversationId = conversation.id;
          qc.setQueryData(["conversation", conversationId], conversation);
          patchSending(store.getState().sending!, { conversationId });
          // Follow the new conversation unless the user has opened another one meanwhile.
          if (store.getState().activeId === null) store.setState({ activeId: conversationId });
        }
        const res = await api.post<MessageSendOut>(`/assistant/conversations/${conversationId}/messages`, {
          content,
          pasted,
          timezone: browserTimezone(),
          task_ids: attached.map((t) => t.id),
        });
        if (!stillMine()) return;
        await applyReply(conversationId, res);
        // The user has moved on, so say that the answer is there.
        if (!isOnScreen(conversationId)) {
          const id = conversationId;
          toast.message(res.pending_approval ? "Your plan is ready to review." : "Your chat reply is ready.", {
            action: { label: "Open", onClick: () => store.setState({ activeId: id, open: true }) },
          });
        }
      } catch (err) {
        if (!stillMine()) return;
        toast.error(errorMessage(err));
        // Give the message back so it can be sent again, without touching anything typed since.
        store.setState((s) => (s.activeId === conversationId && !s.input ? { input: content, pasted, attached } : s));
      }
      store.setState({ sending: null });
      reload(conversationId);
    }

    /** Asks the server to stop the reply. The request in `send` then returns with a "stopped" message. */
    async function stop() {
      const current = store.getState().sending;
      if (!current || current.stopping) return;
      patchSending(current, { stopping: true });
      try {
        // The message may still be on its way to the server, so keep asking briefly.
        // 20 tries, 250 ms apart: about 5 seconds.
        for (let i = 0; i < 20; i++) {
          const now = store.getState().sending;
          if (!now?.stopping) return;
          if (now.conversationId) {
            // `stopped` is false while the server has no running reply for this conversation yet.
            const res = await api.post<{ stopped: boolean }>(`/assistant/conversations/${now.conversationId}/stop`);
            if (res.stopped) return;
          }
          await new Promise((r) => window.setTimeout(r, 250));
        }
      } catch (err) {
        toast.error(`Couldn't stop: ${errorMessage(err)}`);
      }
      // It could not be stopped, so make the Stop button usable again.
      const now = store.getState().sending;
      if (now?.stopping) patchSending(now, { stopping: false });
    }

    /** Open the chat and ask something in a new conversation. */
    function ask(prompt: string) {
      if (store.getState().sending) {
        store.getState().setOpen(true);
        toast.message("I'm still working on your last message. Wait for it or press Stop.");
        return;
      }
      // null = start a new conversation.
      store.getState().show(null);
      if (window.location.pathname !== "/assistant") store.getState().setOpen(true);
      void send(prompt);
    }

    /**
     * Answers a plan that waits for approval. `remove` holds the positions of actions the user took out.
     * On approval the server carries out the rest.
     */
    async function decide(approved: boolean, remove: number[] = []) {
      const { activeId, deciding } = store.getState();
      if (!activeId || deciding) return;
      store.setState({ deciding: true });
      try {
        const res = await api.post<MessageSendOut>(`/assistant/conversations/${activeId}/resume`, {
          approved,
          ...(approved && remove.length ? { edits: { remove } } : {}),
        });
        await applyReply(activeId, res);
      } catch (err) {
        toast.error(errorMessage(err));
      } finally {
        store.setState({ deciding: false });
        // Also after an error: some changes may have been saved before it failed.
        reload(activeId);
      }
    }

    return { send, stop, ask, decide };
  }, [qc]);
}
