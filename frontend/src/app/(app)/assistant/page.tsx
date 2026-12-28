"use client";

import * as React from "react";
import { useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCircle2,
  CornerDownLeft,
  MessageSquarePlus,
  Plus,
  Send,
  ShieldCheck,
  Sparkles,
  Trash2,
  UserRound,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useConversation, useConversations, useRefreshTasks } from "@/lib/hooks";
import type { ConversationDetailOut, MessageOut, MessageSendOut, PendingApproval } from "@/lib/types";
import { cn, formatDue, priorityMeta, relativeTime } from "@/lib/utils";
import { Badge, Button, ErrorState, Skeleton, Spinner, Textarea } from "@/components/ui";
import { ConfirmDialog } from "@/components/ui/overlays";
import { PageHeader } from "@/components/page-header";

interface Suggestion {
  label: string;
  prompt: string;
  kind?: string;
}

const FALLBACK_SUGGESTIONS: Suggestion[] = [
  { label: "Plan my day", prompt: "Plan my day", kind: "plan" },
  { label: "What's overdue?", prompt: "What's overdue?", kind: "query" },
  { label: "What should I focus on?", prompt: "What should I focus on today?", kind: "query" },
  { label: "Summarize my week", prompt: "Give me an overview of my week", kind: "query" },
  { label: "Plan my week", prompt: "Plan my week and block time for my top priorities", kind: "plan" },
];

function browserTimezone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

function ActionSummary({ action, index }: { action: PendingApproval["actions"][number]; index: number }) {
  const type = String(action.type || "action");
  const label = action.label || action.title || type;
  const extra: string[] = [];
  if (action.priority !== undefined && action.priority !== null && typeof action.priority === "number") {
    const pm = priorityMeta(action.priority);
    extra.push(`${pm.code} · ${pm.label}`);
  }
  if (action.due_at) extra.push(`due ${formatDue(String(action.due_at))}`);
  if (Array.isArray(action.subtasks) && action.subtasks.length) extra.push(`${action.subtasks.length} subtask${action.subtasks.length === 1 ? "" : "s"}`);
  if (action.category && typeof action.category === "object" && action.category !== null && "name" in (action.category as Record<string, unknown>)) {
    extra.push(String((action.category as Record<string, unknown>).name));
  }
  const reason = action.reason ? String(action.reason) : "";
  return (
    <li className="flex items-start gap-2.5 py-2">
      <span className="mono mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-2 text-[10.5px] text-ink-2">
        {index + 1}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone={type === "create_task" ? "pine" : "slate"} className="!py-0 !text-[10px] uppercase tracking-wide">
            {type.replace(/_/g, " ")}
          </Badge>
          <span className="text-[13.5px] font-medium leading-snug text-ink">{String(label)}</span>
        </div>
        {extra.length ? <div className="mono mt-0.5 text-[11px] text-muted">{extra.join(" · ")}</div> : null}
        {reason ? <p className="mt-0.5 text-[12px] leading-snug text-ink-2">{reason}</p> : null}
      </div>
    </li>
  );
}

function ApprovalCard({
  approval,
  busy,
  onDecision,
}: {
  approval: PendingApproval;
  busy: boolean;
  onDecision: (approved: boolean, remove?: number[]) => void;
}) {
  const actions = approval.actions ?? [];
  const [removed, setRemoved] = React.useState<Set<number>>(new Set());

  React.useEffect(() => {
    setRemoved(new Set());
  }, [approval]);

  const keepCount = actions.length - removed.size;
  const hasActions = actions.length > 0;

  function toggle(i: number) {
    setRemoved((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  }

  return (
    <section
      className="animate-rise rounded-2xl border border-orange/35 bg-orange-soft/40 p-4"
      aria-label="Plan awaiting your approval"
      data-testid="approval-card"
    >
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-orange text-white">
          <ShieldCheck className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="eyebrow !mb-0.5 !text-orange">Approval required · nothing has been changed yet</div>
          <h3 className="font-display text-[20px] leading-tight tracking-[-0.01em] text-ink">{approval.title || "Proposed plan"}</h3>
        </div>
      </div>

      {approval.summary ? (
        <div className="md mt-2.5 text-[13.5px] text-ink-2">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{approval.summary}</ReactMarkdown>
        </div>
      ) : null}

      {approval.warnings?.length ? (
        <ul className="mt-2.5 space-y-1">
          {approval.warnings.map((w, i) => (
            <li key={i} className="flex items-start gap-1.5 text-[12px] leading-snug text-amber">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {w}
            </li>
          ))}
        </ul>
      ) : null}

      {hasActions ? (
        <div className="mt-3 rounded-xl border border-line bg-surface/80 px-3 py-1">
          <div className="flex items-center justify-between border-b border-line py-2">
            <span className="text-[12px] font-semibold text-ink">
              {actions.length} proposed change{actions.length === 1 ? "" : "s"}
            </span>
            <span className="text-[11.5px] text-muted">Uncheck anything you don&apos;t want applied.</span>
          </div>
          <ul className="divide-y divide-line/70">
            {actions.map((a, i) => {
              const keep = !removed.has(i);
              return (
                <li key={i} className={cn("flex items-start gap-2.5", !keep && "opacity-45")}>
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={keep}
                    aria-label={`${keep ? "Exclude" : "Include"} change ${i + 1}`}
                    onClick={() => toggle(i)}
                    className={cn(
                      "mt-2.5 flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[5px] border transition-colors",
                      keep ? "border-orange bg-orange text-white" : "border-line-strong bg-surface text-transparent",
                    )}
                  >
                    <Check className="h-3 w-3" strokeWidth={3} />
                  </button>
                  <div className="min-w-0 flex-1">
                    <ActionSummary action={a} index={i} />
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <p className="mt-3 text-[12.5px] text-muted">This plan has no concrete task changes to apply.</p>
      )}

      <div className="mt-3.5 flex flex-wrap items-center gap-2">
        <Button
          variant="signal"
          size="sm"
          loading={busy}
          disabled={!hasActions || keepCount === 0}
          onClick={() => onDecision(true, Array.from(removed).sort((a, b) => a - b))}
          data-testid="approve-plan"
        >
          <Check className="h-3.5 w-3.5" />
          {keepCount === actions.length ? `Approve & apply ${keepCount} change${keepCount === 1 ? "" : "s"}` : `Approve ${keepCount} of ${actions.length}`}
        </Button>
        <Button variant="outline" size="sm" disabled={busy} onClick={() => onDecision(false)} data-testid="reject-plan">
          <X className="h-3.5 w-3.5" /> Reject plan
        </Button>
        <span className="ml-auto hidden text-[11.5px] text-muted sm:inline">You can also just reply with changes — nothing runs until you approve.</span>
      </div>
    </section>
  );
}

function MessageBubble({ message }: { message: MessageOut }) {
  const isUser = message.role === "user";
  const meta = message.meta ?? {};
  const usedAi = meta.used_ai === true;
  const provider = typeof meta.provider === "string" ? meta.provider : null;
  const notes = Array.isArray(meta.notes) ? (meta.notes as unknown[]).map(String).filter(Boolean) : [];
  const isError = meta.error === true || meta.timed_out === true;

  if (isUser) {
    return (
      <div className="flex justify-end gap-2.5" data-testid="message-user">
        <div className="max-w-[85%] rounded-2xl rounded-tr-md bg-ink px-3.5 py-2.5 text-[14px] leading-relaxed text-paper">
          <p className="whitespace-pre-wrap break-words">{message.content}</p>
        </div>
        <span className="mt-0.5 hidden h-7 w-7 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-ink-2 sm:flex">
          <UserRound className="h-3.5 w-3.5" />
        </span>
      </div>
    );
  }

  return (
    <div className="flex items-start gap-2.5" data-testid="message-assistant">
      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-orange-soft text-orange">
        <Bot className="h-3.5 w-3.5" />
      </span>
      <div className="min-w-0 max-w-[92%] flex-1">
        <div className={cn("rounded-2xl rounded-tl-md border bg-surface px-3.5 py-2.5", isError ? "border-danger/30" : "border-line")}>
          <div className="md text-[14px] leading-relaxed text-ink">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.content || "…"}</ReactMarkdown>
          </div>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-2 px-1 text-[11px] text-muted">
          <span className="mono">{new Date(message.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
          {meta.approval_decision ? (
            <span className="inline-flex items-center gap-1">
              {meta.approval_decision.approved ? <CheckCircle2 className="h-3 w-3 text-pine" /> : <X className="h-3 w-3 text-muted" />}
              {meta.approval_decision.approved ? "Approved by you" : "Rejected by you"}
            </span>
          ) : null}
          {provider ? (
            <span className={cn("mono rounded-full px-1.5 py-0.5 text-[10px]", usedAi ? "bg-aster-soft text-aster" : "bg-surface-2 text-muted")}>
              {usedAi ? `AI · ${provider}` : "Built-in rules"}
            </span>
          ) : null}
          {notes.slice(0, 2).map((n, i) => (
            <span key={i} className="text-[11px] italic">
              {n}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

function AssistantInner() {
  const searchParams = useSearchParams();
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  const conversations = useConversations();
  const [activeId, setActiveId] = React.useState<string | null>(null);
  const [input, setInput] = React.useState("");
  const [sending, setSending] = React.useState(false);
  const [deciding, setDeciding] = React.useState(false);
  const [confirmDelete, setConfirmDelete] = React.useState<string | null>(null);
  const [deleting, setDeleting] = React.useState(false);
  const detail = useConversation(activeId);
  const bottomRef = React.useRef<HTMLDivElement>(null);
  const textareaRef = React.useRef<HTMLTextAreaElement>(null);
  const promptHandled = React.useRef(false);

  const suggestions = useQuery<{ items: Suggestion[] }>({
    queryKey: ["assistant", "suggestions"],
    queryFn: () => api.get<{ items: Suggestion[] }>("/assistant/suggestions"),
    staleTime: 300_000,
  });
  const suggestionItems = suggestions.data?.items?.length ? suggestions.data.items : FALLBACK_SUGGESTIONS;

  const messages = detail.data?.messages ?? [];
  const approval = detail.data?.pending_approval ?? null;

  React.useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, approval, sending, activeId]);

  const sendMessage = React.useCallback(
    async (raw: string) => {
      const content = raw.trim();
      if (!content || sending) return;
      setSending(true);
      setInput("");
      try {
        let convId = activeId;
        if (!convId) {
          const conv = await api.post<ConversationDetailOut>("/assistant/conversations", {});
          convId = conv.id;
          setActiveId(convId);
        }
        const res = await api.post<MessageSendOut>(`/assistant/conversations/${convId}/messages`, {
          content,
          timezone: browserTimezone(),
        });
        qc.setQueryData<ConversationDetailOut>(["conversation", convId], (prev) => {
          if (!prev) return prev;
          const seen = new Set(prev.messages.map((m) => m.id));
          const merged = [...prev.messages, ...res.messages.filter((m) => !seen.has(m.id))];
          return { ...prev, messages: merged, pending_approval: res.pending_approval, last_message_at: res.messages[res.messages.length - 1]?.created_at ?? prev.last_message_at };
        });
        await qc.invalidateQueries({ queryKey: ["conversation", convId] });
        await qc.invalidateQueries({ queryKey: ["conversations"] });
        refresh();
        if (res.pending_approval) {
          toast.message("Plan ready — review and approve the changes.");
        }
      } catch (err) {
        toast.error(errorMessage(err));
        setInput(content);
      } finally {
        setSending(false);
        window.setTimeout(() => textareaRef.current?.focus(), 30);
      }
    },
    [activeId, qc, refresh, sending],
  );

  // Deep link: /assistant?prompt=... starts a fresh conversation with that prompt.
  React.useEffect(() => {
    if (promptHandled.current) return;
    const prompt = searchParams.get("prompt");
    if (!prompt) return;
    promptHandled.current = true;
    void sendMessage(prompt);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function decide(approved: boolean, remove?: number[]) {
    if (!activeId || deciding) return;
    setDeciding(true);
    try {
      const body: Record<string, unknown> = { approved };
      if (approved && remove && remove.length) body.edits = { remove };
      const res = await api.post<MessageSendOut>(`/assistant/conversations/${activeId}/resume`, body);
      qc.setQueryData<ConversationDetailOut>(["conversation", activeId], (prev) => {
        if (!prev) return prev;
        const seen = new Set(prev.messages.map((m) => m.id));
        const merged = [...prev.messages, ...res.messages.filter((m) => !seen.has(m.id))];
        return { ...prev, messages: merged, pending_approval: res.pending_approval };
      });
      await qc.invalidateQueries({ queryKey: ["conversation", activeId] });
      await qc.invalidateQueries({ queryKey: ["conversations"] });
      refresh();
      toast.success(approved ? "Plan approved and applied." : "Plan rejected — nothing was changed.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeciding(false);
    }
  }

  async function newConversation() {
    setActiveId(null);
    setInput("");
    window.setTimeout(() => textareaRef.current?.focus(), 40);
  }

  async function removeConversation(id: string) {
    setDeleting(true);
    try {
      await api.del(`/assistant/conversations/${id}`);
      if (activeId === id) setActiveId(null);
      await qc.invalidateQueries({ queryKey: ["conversations"] });
      toast.success("Conversation deleted.");
      setConfirmDelete(null);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  }

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  const lastMeta = lastAssistant?.meta ?? null;

  return (
    <div>
      <PageHeader
        eyebrow="LangGraph copilot"
        title="AI Assistant"
        description="Ask about your day, brainstorm a plan, or capture work in plain language. Planning changes always pause for your approval before anything is created or edited."
        actions={
          <Button variant="outline" size="sm" onClick={() => void newConversation()}>
            <MessageSquarePlus className="h-3.5 w-3.5" /> New conversation
          </Button>
        }
      />

      <div className="grid gap-4 lg:grid-cols-[270px_minmax(0,1fr)]">
        {/* Conversations */}
        <aside className="card flex max-h-[300px] flex-col overflow-hidden lg:max-h-[calc(100vh-220px)] lg:min-h-[520px]" aria-label="Conversations">
          <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
            <span className="eyebrow !mb-0">History</span>
            <span className="mono text-[10.5px] text-muted">{conversations.data?.length ?? 0}</span>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5">
            {conversations.isLoading ? (
              <div className="space-y-1.5 p-1">
                {Array.from({ length: 4 }).map((_, i) => (
                  <Skeleton key={i} className="h-12" />
                ))}
              </div>
            ) : (conversations.data ?? []).length === 0 ? (
              <p className="px-2.5 py-6 text-center text-[12.5px] text-muted">No conversations yet. Start one below.</p>
            ) : (
              <ul className="space-y-0.5">
                {(conversations.data ?? []).map((c) => (
                  <li key={c.id} className="group relative">
                    <button
                      type="button"
                      onClick={() => setActiveId(c.id)}
                      aria-current={activeId === c.id ? "true" : undefined}
                      className={cn(
                        "w-full rounded-xl px-2.5 py-2 pr-8 text-left transition-colors",
                        activeId === c.id ? "bg-ink text-paper" : "hover:bg-surface-2",
                      )}
                    >
                      <span className="block truncate text-[13px] font-medium">{c.title || "New conversation"}</span>
                      <span className={cn("mt-0.5 block truncate text-[11.5px]", activeId === c.id ? "text-paper/65" : "text-muted")}>
                        {c.preview || `${c.message_count ?? 0} messages`}
                      </span>
                      <span className={cn("mono mt-0.5 block text-[10px]", activeId === c.id ? "text-paper/50" : "text-muted/80")}>
                        {relativeTime(c.last_message_at || c.created_at)}
                      </span>
                    </button>
                    <button
                      type="button"
                      aria-label={`Delete conversation ${c.title || ""}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setConfirmDelete(c.id);
                      }}
                      className={cn(
                        "absolute right-1.5 top-2 rounded-full p-1 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100",
                        activeId === c.id ? "text-paper/60 hover:bg-paper/15 hover:text-paper" : "text-muted hover:bg-line hover:text-danger",
                      )}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>

        {/* Chat panel */}
        <section className="card flex min-h-[560px] flex-col overflow-hidden lg:h-[calc(100vh-220px)]" aria-label="Chat">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
            <div className="min-w-0">
              <div className="eyebrow !mb-0">Conversation</div>
              <h2 className="truncate font-display text-[18px] leading-tight text-ink">
                {detail.data?.title || (activeId ? "Conversation" : "New conversation")}
              </h2>
            </div>
            {lastMeta ? (
              <Badge tone={lastMeta.used_ai ? "aster" : "pine"} className="!text-[10.5px]">
                <Sparkles className="h-3 w-3" />
                {lastMeta.used_ai ? `${String(lastMeta.provider ?? "ai")}${lastMeta.model ? ` · ${String(lastMeta.model)}` : ""}` : "Built-in rules (no model needed)"}
              </Badge>
            ) : null}
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto px-3 py-4 sm:px-5">
            {!activeId && messages.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center px-2 py-6 text-center">
                <span className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-orange-soft text-orange">
                  <Sparkles className="h-5 w-5" />
                </span>
                <h3 className="font-display text-[24px] leading-tight tracking-[-0.015em] text-ink">What should we clear off your plate?</h3>
                <p className="mt-1.5 max-w-md text-[13.5px] leading-relaxed text-muted">
                  I can see your real tasks, deadlines and job applications. Ask a question, or ask for a plan — I&apos;ll propose steps and wait for your go-ahead.
                </p>
                <div className="mt-5 flex max-w-lg flex-wrap justify-center gap-2">
                  {suggestionItems.map((s) => (
                    <button
                      key={s.prompt}
                      type="button"
                      onClick={() => void sendMessage(s.prompt)}
                      className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] font-medium text-ink-2 transition-colors hover:border-orange/50 hover:bg-orange-soft/40 hover:text-ink"
                    >
                      {s.kind === "plan" ? <Sparkles className="h-3 w-3 text-orange" /> : null}
                      {s.label}
                    </button>
                  ))}
                </div>
              </div>
            ) : detail.isLoading && activeId ? (
              <div className="space-y-4">
                <Skeleton className="ml-auto h-12 w-2/3 rounded-2xl" />
                <Skeleton className="h-28 w-5/6 rounded-2xl" />
                <Skeleton className="ml-auto h-10 w-1/2 rounded-2xl" />
              </div>
            ) : detail.isError ? (
              <ErrorState message={errorMessage(detail.error)} onRetry={() => void detail.refetch()} />
            ) : (
              <>
                {messages.map((m) => (
                  <MessageBubble key={m.id} message={m} />
                ))}
                {sending ? (
                  <div className="flex items-start gap-2.5" aria-live="polite">
                    <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-orange-soft text-orange">
                      <Bot className="h-3.5 w-3.5" />
                    </span>
                    <div className="flex items-center gap-2 rounded-2xl rounded-tl-md border border-line bg-surface px-3.5 py-2.5 text-[13px] text-muted">
                      <Spinner className="h-3.5 w-3.5" /> Thinking through your tasks…
                    </div>
                  </div>
                ) : null}
                {approval && !sending ? <ApprovalCard approval={approval} busy={deciding} onDecision={(ok, remove) => void decide(ok, remove)} /> : null}
              </>
            )}
            <div ref={bottomRef} />
          </div>

          {/* Composer */}
          <div className="border-t border-line bg-surface p-3">
            {activeId && !approval ? (
              <div className="mb-2 flex flex-wrap gap-1.5">
                {suggestionItems.slice(0, 4).map((s) => (
                  <button
                    key={s.prompt}
                    type="button"
                    disabled={sending}
                    onClick={() => void sendMessage(s.prompt)}
                    className="rounded-full border border-line bg-surface-2/60 px-2.5 py-1 text-[11.5px] text-ink-2 transition-colors hover:border-line-strong hover:bg-surface-2 hover:text-ink disabled:opacity-50"
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            ) : null}
            <form
              className="flex items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void sendMessage(input);
              }}
            >
              <Textarea
                ref={textareaRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void sendMessage(input);
                  }
                }}
                rows={1}
                maxLength={6000}
                placeholder={approval ? "Approve, reject, or ask for changes to the plan…" : "Ask about your tasks, or say what needs planning…"}
                aria-label="Message the assistant"
                className="min-h-[42px] max-h-36 flex-1 resize-none rounded-xl py-2.5 text-[14px]"
                disabled={sending}
              />
              <Button type="submit" variant="signal" size="icon" className="!h-[42px] !w-[42px] shrink-0" aria-label="Send message" disabled={!input.trim() || sending}>
                {sending ? <Spinner className="text-white" /> : <Send className="h-4 w-4" />}
              </Button>
            </form>
            <p className="mt-1.5 px-1 text-[11px] text-muted">
              <CornerDownLeft className="mr-1 inline h-3 w-3" />
              Enter to send · Shift+Enter for a new line. CRUD and questions never touch a model unless they need language understanding; plans always need your approval.
            </p>
          </div>
        </section>
      </div>

      <ConfirmDialog
        open={!!confirmDelete}
        onOpenChange={(open) => {
          if (!open) setConfirmDelete(null);
        }}
        title="Delete this conversation?"
        description="Its messages and saved checkpoint are removed. Tasks or plans it already applied stay as they are."
        confirmLabel="Delete conversation"
        loading={deleting}
        onConfirm={() => {
          if (confirmDelete) void removeConversation(confirmDelete);
        }}
      />
    </div>
  );
}

export default function AssistantPage() {
  return (
    <React.Suspense
      fallback={
        <div className="grid gap-4 lg:grid-cols-[270px_minmax(0,1fr)]">
          <Skeleton className="h-[520px] rounded-2xl" />
          <Skeleton className="h-[520px] rounded-2xl" />
        </div>
      }
    >
      <AssistantInner />
    </React.Suspense>
  );
}
