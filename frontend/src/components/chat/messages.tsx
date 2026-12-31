"use client";

/**
 * Pieces of a chat conversation: user and assistant bubbles, and the approval card. Used by chat/thread.
 * Key rule: the assistant never changes tasks by itself. It proposes a plan, and only the actions
 * the user keeps ticked on the ApprovalCard are applied.
 */

import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AlertTriangle, Bot, Check, CheckCircle2, Paperclip, ShieldCheck, X } from "lucide-react";
import type { MessageOut, PendingApproval } from "@/lib/types";
import { cn, formatDue, priorityMeta } from "@/lib/utils";
import { Badge, Button } from "@/components/ui";

/** One proposed change in a plan, e.g. "create task", with its priority, due date, subtasks and reason. */
function ActionSummary({ action, index }: { action: PendingApproval["actions"][number]; index: number }) {
  // Actions come from the AI as loosely typed JSON, so each field is checked before it is shown.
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
  const description = typeof action.description === "string" ? action.description : "";
  const link = typeof action.link === "string" ? action.link : "";
  return (
    <div className="flex items-start gap-2.5 py-2">
      <span className="mono mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-2 text-[10.5px] text-ink-2">
        {index + 1}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone={type === "create_task" ? "pine" : type === "delete_task" ? "orange" : "slate"} className="!py-0 !text-[10px] uppercase tracking-wide">
            {type.replace(/_/g, " ")}
          </Badge>
          <span className="text-[13.5px] font-medium leading-snug text-ink">{String(label)}</span>
        </div>
        {extra.length ? <div className="mono mt-0.5 text-[11px] text-muted">{extra.join(" · ")}</div> : null}
        {description ? <p className="mt-1 line-clamp-4 whitespace-pre-wrap break-words text-[12px] leading-snug text-ink-2">{description}</p> : null}
        {link ? <p className="mt-1 truncate text-[12px] text-muted">Link: <span className="text-ink-2">{link}</span></p> : null}
        {reason ? <p className="mt-0.5 text-[12px] leading-snug text-ink-2">{reason}</p> : null}
      </div>
    </div>
  );
}

/**
 * Card with the proposed plan. `onDecision(true, remove)` applies it without the listed action numbers;
 * `onDecision(false)` rejects it. The parent sends the decision to the server.
 */
export function ApprovalCard({
  approval,
  busy,
  onDecision,
}: {
  approval: PendingApproval;
  busy: boolean;
  onDecision: (approved: boolean, remove?: number[]) => void;
}) {
  const actions = approval.actions ?? [];
  // Positions of the actions the user unticked. The server also identifies them by position.
  const [removed, setRemoved] = React.useState<Set<number>>(new Set());

  // A new plan starts with everything ticked, because old positions no longer mean the same action.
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
      {/* Title */}
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-orange text-white">
          <ShieldCheck className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="eyebrow !mb-0.5 !text-orange">Approval required · nothing has been changed yet</div>
          <h3 className="font-display text-[20px] leading-tight tracking-[-0.01em] text-ink">{approval.title || "Proposed changes"}</h3>
        </div>
      </div>

      {/* Warnings about the plan */}
      {approval.warnings?.length ? (
        <ul className="mt-2.5 space-y-1">
          {approval.warnings.map((w, i) => (
            <li key={i} className="flex items-start gap-1.5 text-[12px] leading-snug text-amber">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {w}
            </li>
          ))}
        </ul>
      ) : null}

      {/* List of changes, each with a tick box */}
      {hasActions ? (
        <div className="mt-3 rounded-xl border border-line bg-surface/80 px-3 py-1">
          <div className="flex items-center justify-between border-b border-line py-2">
            <span className="text-[12px] font-semibold text-ink">
              {actions.length} proposed change{actions.length === 1 ? "" : "s"}
            </span>
            <span className="text-[11.5px] text-muted">Uncheck anything you don&apos;t want applied.</span>
          </div>
          <ul className="max-h-80 divide-y divide-line/70 overflow-y-auto">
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

      {/* Approve and reject */}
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
          <X className="h-3.5 w-3.5" /> Reject
        </Button>
      </div>
    </section>
  );
}

/** The user's own message. Also used by the thread as a preview until the server has stored the message. */
export function UserBubble({ content, taskCount = 0 }: { content: string; taskCount?: number }) {
  return (
    <div className="flex justify-end" data-testid="message-user">
      <div className="max-w-[85%] rounded-2xl rounded-tr-md bg-ink px-3.5 py-2.5 text-[14px] leading-relaxed text-paper">
        <p className="whitespace-pre-wrap break-words">{content}</p>
        {taskCount ? (
          <p className="mt-1 flex items-center gap-1 text-[11.5px] text-paper/65">
            <Paperclip className="h-3 w-3" /> {taskCount} task{taskCount === 1 ? "" : "s"} attached
          </p>
        ) : null}
      </div>
    </div>
  );
}

/** A stored message. Assistant text is Markdown; the line under it shows who wrote it (AI model or built-in rules). */
export function MessageBubble({ message }: { message: MessageOut }) {
  const isUser = message.role === "user";
  // `meta` is free-form JSON saved by the backend, so every field is optional and checked by type.
  const meta = message.meta ?? {};
  const usedAi = meta.used_ai === true;
  const provider = typeof meta.provider === "string" ? meta.provider : null;
  const notes = Array.isArray(meta.notes) ? (meta.notes as unknown[]).map(String).filter(Boolean) : [];
  const isError = meta.error === true || meta.timed_out === true;

  if (isUser) {
    const attached = Array.isArray(meta.attached_tasks) ? meta.attached_tasks.length : 0;
    return <UserBubble content={message.content} taskCount={attached} />;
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
        {/* Time, approval result, source and notes */}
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
