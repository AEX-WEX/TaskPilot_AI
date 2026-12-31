"use client";

/**
 * Docked chat panel, mounted once by the app shell so it stays open while the user moves between pages.
 * It shows either the current conversation or the history list. State is in stores/chat, shared with the /assistant page.
 */

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { History, Maximize2, MessageSquarePlus, X } from "lucide-react";
import { useConversation } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { ConversationList } from "@/components/chat/conversation-list";
import { ChatThread } from "@/components/chat/thread";
import { useChatStore } from "@/stores/chat";

const ICON_BUTTON = "flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-2 hover:text-ink";

/** Chat docked on the right of any page. The full chat page shows the same conversation, so it is hidden there. */
export function ChatPanel() {
  const open = useChatStore((s) => s.open);
  const pathname = usePathname();
  return open && pathname !== "/assistant" ? <Panel /> : null;
}

/** The panel itself. Kept apart from ChatPanel so its conversation query only runs while the panel is open. */
function Panel() {
  const activeId = useChatStore((s) => s.activeId);
  const setOpen = useChatStore((s) => s.setOpen);
  const show = useChatStore((s) => s.show);
  const detail = useConversation(activeId);
  // True while the history list is shown instead of the messages.
  const [history, setHistory] = React.useState(false);
  const title = history ? "History" : activeId ? detail.data?.title || "Chat" : "New chat";

  return (
    <aside
      aria-label="Chat"
      // The data-chat-panel attribute also drives the --chat-w width in globals.css, which keeps toasts and floating bars clear of the chat.
      data-chat-panel
      className="animate-fade-in fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l border-line-strong bg-paper-2 shadow-[var(--shadow-pop)] sm:w-[400px] xl:shadow-none"
      onKeyDown={(e) => {
        // Dialogs opened from here render elsewhere and handle Escape themselves.
        if (e.key === "Escape" && !e.defaultPrevented && e.currentTarget.contains(e.target as Node)) {
          e.preventDefault();
          setOpen(false);
        }
      }}
    >
      {/* Title and buttons: new chat, history, full page, close */}
      <div className="flex h-14 shrink-0 items-center gap-0.5 border-b border-line pl-4 pr-2">
        <h2 className="min-w-0 flex-1 truncate font-display text-[17px] leading-tight text-ink">{title}</h2>
        <button
          type="button"
          className={ICON_BUTTON}
          aria-label="New chat"
          title="New chat"
          onClick={() => {
            setHistory(false);
            show(null);
          }}
        >
          <MessageSquarePlus className="h-4 w-4" />
        </button>
        <button
          type="button"
          className={cn(ICON_BUTTON, history && "bg-surface-2 text-ink")}
          aria-label="Chat history"
          title="Chat history"
          aria-pressed={history}
          onClick={() => setHistory((h) => !h)}
        >
          <History className="h-4 w-4" />
        </button>
        <Link href="/assistant" className={ICON_BUTTON} aria-label="Open full page" title="Open full page">
          <Maximize2 className="h-4 w-4" />
        </Link>
        <button type="button" className={ICON_BUTTON} aria-label="Close chat" title="Close chat (Esc)" onClick={() => setOpen(false)}>
          <X className="h-4 w-4" />
        </button>
      </div>
      {history ? <ConversationList onPick={() => setHistory(false)} /> : <ChatThread compact />}
    </aside>
  );
}
