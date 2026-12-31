"use client";

/**
 * List of past conversations. Used by the docked chat panel and the /assistant page.
 * Clicking a row shows that conversation. A row can also be deleted, after a confirmation.
 */

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useConversations } from "@/lib/hooks";
import { cn, relativeTime } from "@/lib/utils";
import { ErrorState, Skeleton } from "@/components/ui";
import { ConfirmDialog } from "@/components/ui/overlays";
import { useChatStore } from "@/stores/chat";

/** `onPick` runs after a conversation is chosen; the docked panel uses it to leave the history view. */
export function ConversationList({ onPick }: { onPick?: () => void }) {
  const qc = useQueryClient();
  const conversations = useConversations();
  const activeId = useChatStore((s) => s.activeId);
  // Conversation that is waiting for a reply. It can't be deleted until the reply arrives.
  const busyId = useChatStore((s) => s.sending?.conversationId);
  const show = useChatStore((s) => s.show);
  // Id of the conversation waiting for the "Delete?" answer.
  const [confirmDelete, setConfirmDelete] = React.useState<string | null>(null);
  const [deleting, setDeleting] = React.useState(false);

  /** Deletes a conversation for good. If it is the one on screen, the chat goes back to a new, empty one. */
  async function remove(id: string) {
    setDeleting(true);
    try {
      await api.del(`/assistant/conversations/${id}`);
      // Read the store now, not at render time: the user may have switched conversation while the request ran.
      if (useChatStore.getState().activeId === id) show(null);
      qc.removeQueries({ queryKey: ["conversation", id] });
      await qc.invalidateQueries({ queryKey: ["conversations"] });
      setConfirmDelete(null);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  }

  const items = conversations.data ?? [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
      {conversations.isLoading ? (
        <div className="space-y-1.5 p-1">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-12" />
          ))}
        </div>
      ) : conversations.isError ? (
        <ErrorState message={errorMessage(conversations.error)} onRetry={() => void conversations.refetch()} />
      ) : items.length === 0 ? (
        <p className="px-2.5 py-6 text-center text-[12.5px] text-muted">No conversations yet.</p>
      ) : (
        <ul className="space-y-0.5">
          {items.map((c) => {
            const active = activeId === c.id;
            return (
              <li key={c.id} className="group relative">
                <button
                  type="button"
                  onClick={() => {
                    show(c.id);
                    onPick?.();
                  }}
                  aria-current={active ? "true" : undefined}
                  className={cn("w-full rounded-xl px-2.5 py-2 pr-8 text-left transition-colors", active ? "bg-ink text-paper" : "hover:bg-surface-2")}
                >
                  <span className="block truncate text-[13px] font-medium">{c.title || "New conversation"}</span>
                  <span className={cn("mt-0.5 block truncate text-[11.5px]", active ? "text-paper/65" : "text-muted")}>
                    {c.preview || `${c.message_count ?? 0} messages`}
                  </span>
                  <span className={cn("mono mt-0.5 block text-[10px]", active ? "text-paper/65" : "text-muted")}>
                    {relativeTime(c.last_message_at || c.created_at)}
                  </span>
                </button>
                {busyId === c.id ? null : (
                  <button
                    type="button"
                    aria-label={`Delete conversation ${c.title || ""}`}
                    onClick={() => setConfirmDelete(c.id)}
                    className={cn(
                      "absolute right-1.5 top-2 rounded-full p-1 transition-opacity focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100",
                      active ? "text-paper/60 hover:bg-paper/15 hover:text-paper" : "text-muted hover:bg-line hover:text-danger",
                    )}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {/* Delete confirmation */}
      <ConfirmDialog
        open={!!confirmDelete}
        onOpenChange={(open) => {
          if (!open) setConfirmDelete(null);
        }}
        title="Delete this conversation?"
        description="Its messages are removed for good. Tasks and plans it already applied stay as they are."
        confirmLabel="Delete conversation"
        loading={deleting}
        onConfirm={() => {
          if (confirmDelete) void remove(confirmDelete);
        }}
      />
    </div>
  );
}
