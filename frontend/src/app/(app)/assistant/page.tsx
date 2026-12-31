/**
 * AI Assistant page (/assistant): the full-page chat, with the list of past conversations beside it.
 * It shares its state (stores/chat) with the docked chat panel, so a conversation continues in either place.
 * Nothing the assistant plans is applied until the user approves it.
 */
"use client";

import * as React from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { MessageSquarePlus } from "lucide-react";
import { useChatActions } from "@/lib/chat";
import { useConversation } from "@/lib/hooks";
import { Button, Skeleton } from "@/components/ui";
import { ConversationList } from "@/components/chat/conversation-list";
import { ChatThread } from "@/components/chat/thread";
import { PageHeader } from "@/components/page-header";
import { useChatStore } from "@/stores/chat";

// Page content. Kept apart from the default export because useSearchParams needs a Suspense boundary above it.
function Assistant() {
  const router = useRouter();
  const prompt = useSearchParams().get("prompt");
  // A ref, not state: the prompt must be sent once even if the effect runs again before the URL is cleaned.
  const promptHandled = React.useRef(false);
  const { ask } = useChatActions();
  const activeId = useChatStore((s) => s.activeId);
  const show = useChatStore((s) => s.show);
  const detail = useConversation(activeId);

  // Deep link: /assistant?prompt=... The URL is cleaned so a page refresh doesn't ask again.
  React.useEffect(() => {
    if (!prompt || promptHandled.current) return;
    promptHandled.current = true;
    ask(prompt);
    router.replace("/assistant");
  }, [prompt, ask, router]);

  return (
    <div>
      <PageHeader
        eyebrow="Copilot"
        title="AI Assistant"
        description="Ask about your day or plan your work. Plans always wait for your approval before anything changes."
        actions={
          <Button variant="outline" size="sm" onClick={() => show(null)}>
            <MessageSquarePlus className="h-3.5 w-3.5" /> New conversation
          </Button>
        }
      />
      <div className="grid gap-4 lg:grid-cols-[270px_minmax(0,1fr)]">
        {/* Past conversations. On small screens this moves below the chat. */}
        <aside className="card order-last flex max-h-[300px] flex-col overflow-hidden lg:order-none lg:h-[calc(100vh-220px)] lg:max-h-none lg:min-h-[480px]" aria-label="Conversations">
          <div className="border-b border-line px-3.5 py-2.5">
            <span className="eyebrow !mb-0">History</span>
          </div>
          <ConversationList />
        </aside>
        {/* The open conversation */}
        <section className="card flex h-[calc(100dvh-200px)] min-h-[440px] flex-col overflow-hidden lg:h-[calc(100vh-220px)] lg:min-h-[480px]" aria-label="Chat">
          <div className="border-b border-line px-4 py-2.5">
            <h2 className="truncate font-display text-[18px] leading-tight text-ink">
              {activeId ? detail.data?.title || "Conversation" : "New conversation"}
            </h2>
          </div>
          <ChatThread />
        </section>
      </div>
    </div>
  );
}

export default function AssistantPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-[520px] rounded-2xl" />}>
      <Assistant />
    </React.Suspense>
  );
}
