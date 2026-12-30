"use client";

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useRefreshTasks } from "@/lib/hooks";
import type { ConversationDetailOut, MessageSendOut } from "@/lib/types";
import { useChatStore, type AttachedTask, type SendingMessage } from "@/stores/chat";

/** Same limit as the API. */
export const MAX_ATTACHED_TASKS = 20;

let lastKey = 0;

function browserTimezone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

function isOnScreen(conversationId: string): boolean {
  const s = useChatStore.getState();
  return s.activeId === conversationId && (s.open || window.location.pathname === "/assistant");
}

export function attachTasks(tasks: AttachedTask[]) {
  if (tasks.length > MAX_ATTACHED_TASKS) {
    toast.message(`Chat can use ${MAX_ATTACHED_TASKS} tasks at a time, so I attached the first ${MAX_ATTACHED_TASKS}.`);
  }
  useChatStore.getState().attach(tasks.slice(0, MAX_ATTACHED_TASKS).map(({ id, title }) => ({ id, title })));
}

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
    const patchSending = (current: SendingMessage, patch: Partial<SendingMessage>) => {
      if (store.getState().sending !== current) return current;
      const next = { ...current, ...patch };
      store.setState({ sending: next });
      return next;
    };

    async function applyReply(conversationId: string, res: MessageSendOut) {
      // A fetch started before the reply would overwrite it with older messages.
      await qc.cancelQueries({ queryKey: ["conversation", conversationId] });
      qc.setQueryData<ConversationDetailOut>(["conversation", conversationId], (prev) => {
        if (!prev) return prev;
        const seen = new Set(prev.messages.map((m) => m.id));
        return {
          ...prev,
          messages: [...prev.messages, ...res.messages.filter((m) => !seen.has(m.id))],
          pending_approval: res.pending_approval,
        };
      });
    }

    function reload(conversationId: string | null) {
      if (conversationId) void qc.invalidateQueries({ queryKey: ["conversation", conversationId] });
      void qc.invalidateQueries({ queryKey: ["conversations"] });
      refreshRef.current();
    }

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
      store.setState((s) => ({ sending: mine, attached: [], ...(s.input === content ? { input: "", pasted: false } : {}) }));
      // Signing out resets the store; a reply arriving later must then be ignored.
      const stillMine = () => store.getState().sending?.key === key;

      let conversationId = activeId;
      try {
        if (!conversationId) {
          const conversation = await api.post<ConversationDetailOut>("/assistant/conversations", {});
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

    async function stop() {
      const current = store.getState().sending;
      if (!current || current.stopping) return;
      patchSending(current, { stopping: true });
      try {
        // The message may still be on its way to the server, so keep asking briefly.
        for (let i = 0; i < 20; i++) {
          const now = store.getState().sending;
          if (!now?.stopping) return;
          if (now.conversationId) {
            const res = await api.post<{ stopped: boolean }>(`/assistant/conversations/${now.conversationId}/stop`);
            if (res.stopped) return;
          }
          await new Promise((r) => window.setTimeout(r, 250));
        }
      } catch (err) {
        toast.error(`Couldn't stop: ${errorMessage(err)}`);
      }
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
      store.getState().show(null);
      if (window.location.pathname !== "/assistant") store.getState().setOpen(true);
      void send(prompt);
    }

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
        reload(activeId);
      }
    }

    return { send, stop, ask, decide };
  }, [qc]);
}
