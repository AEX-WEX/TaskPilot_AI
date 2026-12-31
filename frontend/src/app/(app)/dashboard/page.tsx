/**
 * Dashboard (/dashboard): the start page after signing in. It answers "what should I do next?".
 * Almost everything comes from one GET /dashboard request, which repeats every two minutes.
 * The Copilot Brief is built from rules on the server, so loading this page never calls a model.
 */
"use client";

import * as React from "react";
import Link from "next/link";
import { format } from "date-fns";
import {
  Activity as ActivityIcon,
  ArrowRight,
  CalendarClock,
  Check,
  CheckCircle2,
  Clock,
  Flame,
  Inbox,
  Layers,
  ListChecks,
  Plus,
  Sparkles,
  Trophy,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { useChatActions } from "@/lib/chat";
import { api, errorMessage } from "@/lib/api";
import { useDashboard, useMe, useRefreshTasks, useTaskAction } from "@/lib/hooks";
import type { Task } from "@/lib/types";
import { cn, formatDue, formatMinutes, greetingFor, humanizeAction, priorityMeta, relativeTime } from "@/lib/utils";
import { Button, EmptyState, ErrorState, PriorityTicks, SectionHeading, Skeleton } from "@/components/ui";
import { PageHeader } from "@/components/page-header";
import { CopilotBrief } from "@/components/copilot-brief";
import { TaskRow } from "@/components/task-row";
import { useUI } from "@/stores/ui";

/** One number in the strip at the top. It becomes a link when href is given. */
function StatCell({
  label,
  value,
  hint,
  tone = "default",
  href,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  tone?: "default" | "orange" | "pine" | "amber";
  href?: string;
}) {
  const toneClass =
    tone === "orange" ? "text-orange" : tone === "pine" ? "text-pine" : tone === "amber" ? "text-amber" : "text-ink";
  const body = (
    <div className="flex items-baseline gap-2 px-4 py-2.5" title={hint}>
      <span className={cn("font-display text-[20px] font-medium leading-none tracking-[-0.02em]", toneClass)}>{value}</span>
      <span className="truncate text-[12px] text-muted">{label}</span>
    </div>
  );
  return href ? (
    <Link href={href} className="block transition-colors hover:bg-surface-2/60">
      {body}
    </Link>
  ) : (
    body
  );
}

/**
 * Deadlines the AI suggested for tasks without a date. A suggestion changes nothing until it is accepted.
 * Reads the same cached dashboard query as the page, so it adds no request.
 */
function SuggestedDueCard() {
  const refresh = useRefreshTasks();
  // Both actions refresh all task data afterwards, so the handled suggestion leaves the list.
  const accept = useTaskAction((id: string) => api.post<Task>(`/tasks/${id}/suggested-due/accept`), { success: "Suggested deadline applied." });
  const dismiss = useTaskAction((id: string) => api.post<Task>(`/tasks/${id}/suggested-due/dismiss`), { success: "Suggestion dismissed." });
  const dashboard = useDashboard();
  const items = dashboard.data?.suggested_due ?? [];

  return (
    <section className="card p-4" aria-label="Suggested deadlines">
      <SectionHeading
        eyebrow="AI suggestions · not applied yet"
        title="Suggested deadlines"
        className="mb-2.5"
        action={
          items.length ? (
            <span className="mono rounded-full bg-amber-soft px-2 py-0.5 text-[10.5px] font-semibold text-amber">{items.length}</span>
          ) : null
        }
      />
      {items.length === 0 ? (
        <p className="text-[13px] leading-relaxed text-muted">
          No suggestions right now. When a task has no date but looks time-sensitive, TaskPilot proposes a deadline here — you decide
          whether to apply it.
        </p>
      ) : (
        <ul className="space-y-2">
          {items.slice(0, 4).map((t) => (
            <li key={t.id} className="rounded-xl border border-amber/25 bg-amber-soft/40 p-3">
              <p className="text-[13.5px] font-medium leading-snug text-ink">{t.title}</p>
              <p className="mt-0.5 flex items-center gap-1.5 text-[12px] font-medium text-amber">
                <CalendarClock className="h-3.5 w-3.5" /> {formatDue(t.suggested_due_at)}
              </p>
              {t.suggested_due_reason ? <p className="mt-1 text-[12px] leading-snug text-ink-2">{t.suggested_due_reason}</p> : null}
              <div className="mt-2 flex gap-1.5">
                <Button size="xs" variant="primary" loading={accept.isPending} onClick={() => accept.mutate(t.id)}>
                  <Check className="h-3 w-3" /> Accept
                </Button>
                <Button size="xs" variant="outline" loading={dismiss.isPending} onClick={() => dismiss.mutate(t.id)}>
                  <X className="h-3 w-3" /> Dismiss
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {/* Manual refresh, only for screen readers */}
      {items.length > 0 ? (
        <button type="button" onClick={() => refresh()} className="sr-only">
          Refresh
        </button>
      ) : null}
    </section>
  );
}

export default function DashboardPage() {
  // ask() opens the chat and sends the question in a new conversation.
  const { ask } = useChatActions();
  const dashboard = useDashboard();
  const me = useMe();
  const setQuickAddOpen = useUI((s) => s.setQuickAddOpen);
  const openTask = useUI((s) => s.openTask);
  const data = dashboard.data;

  // The date line and the fallback greeting use the browser's clock.
  const now = new Date();
  const dateLabel = format(now, "EEEE, d MMMM");

  if (dashboard.isLoading) {
    return (
      <div className="space-y-5" aria-busy="true">
        <div className="space-y-2">
          <Skeleton className="h-3 w-40" />
          <Skeleton className="h-10 w-80 max-w-full" />
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
        <Skeleton className="h-[84px] rounded-2xl" />
        <Skeleton className="h-52 rounded-2xl" />
        <div className="grid gap-4 xl:grid-cols-3">
          <Skeleton className="h-80 rounded-2xl xl:col-span-2" />
          <Skeleton className="h-80 rounded-2xl" />
        </div>
      </div>
    );
  }

  if (dashboard.isError || !data) {
    return <ErrorState message={dashboard.isError ? errorMessage(dashboard.error) : "No dashboard data."} onRetry={() => void dashboard.refetch()} />;
  }

  // The page shows short previews. The full lists are on their own pages.
  const c = data.counts;
  const runway = data.runway ?? [];
  const highPriority = data.high_priority ?? [];
  const inbox = data.inbox ?? [];
  const upcoming = data.upcoming ?? [];
  const topRanked = data.top_ranked ?? [];
  const recent = data.recent_activity ?? [];
  const categories = data.categories ?? [];
  // The biggest category fills its bar; the others are drawn in proportion to it.
  const maxCat = Math.max(1, ...categories.map((x) => x.active + x.completed));

  return (
    <div className="space-y-3">
      <PageHeader
        title={data.greeting || greetingFor(me.data?.name ?? "there", now)}
        description={dateLabel}
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => ask("What should I focus on right now?")}>
              What should I focus on?
            </Button>
            <Button variant="outline" size="sm" onClick={() => ask("Plan the rest of my day")}>
              <ListChecks className="h-3.5 w-3.5" /> Plan my day
            </Button>
          </>
        }
      />

      {/* Ledger stat strip */}
      <section className="card grid grid-cols-2 divide-line overflow-hidden sm:grid-cols-3 lg:grid-cols-6 lg:divide-x" aria-label="Workspace ledger">
        <StatCell label="Open" value={c.active} hint="active tasks" href="/all" />
        <StatCell label="Due today" value={c.due_today} hint="before midnight" tone={c.due_today ? "amber" : "default"} href="/today" />
        <StatCell label="Overdue" value={c.overdue} hint={c.overdue ? "needs rescuing" : "all clear"} tone={c.overdue ? "orange" : "pine"} href="/today" />
        <StatCell label="High priority" value={c.high_priority} hint="P0 – P1" tone={c.high_priority ? "orange" : "default"} href="/high-priority" />
        <StatCell label="Done today" value={c.completed_today} hint={`${c.completed_total} all time`} tone="pine" href="/finished" />
        <StatCell label="Focus today" value={formatMinutes(c.focus_minutes_today)} hint="estimated work left" />
      </section>

      <CopilotBrief brief={data.copilot_brief} loading={dashboard.isFetching && !data} />

      <div className="grid gap-3 xl:grid-cols-3">
        <div className="space-y-3 xl:col-span-2">
          {/* Today's Runway timeline */}
          <section className="card p-4" aria-label="Today's Runway">
            <SectionHeading
              title="Today's Runway"
              className="mb-2.5"
              action={
                <Link href="/today" className="inline-flex items-center gap-1 text-[12.5px] font-medium text-orange hover:underline">
                  Today <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              }
            />
            {runway.length === 0 ? (
              <div className="rounded-xl border border-dashed border-line-strong/70 px-4 py-8 text-center">
                <p className="font-display text-lg text-ink">The runway is clear</p>
                <p className="mx-auto mt-1 max-w-sm text-[13px] text-muted">
                  Nothing is due today. Pull something forward from Upcoming, or capture the next thing on your mind.
                </p>
                <div className="mt-3 flex justify-center gap-2">
                  <Button variant="outline" size="sm" onClick={() => setQuickAddOpen(true, "task")}>
                    <Plus className="h-3.5 w-3.5" /> New task
                  </Button>
                  <Link href="/upcoming">
                    <Button variant="ghost" size="sm">
                      Look ahead <ArrowRight className="h-3.5 w-3.5" />
                    </Button>
                  </Link>
                </div>
              </div>
            ) : (
              <ol className="relative">
                {/* One line per task: time, dot coloured by urgency, then the normal task row. Overdue tasks come first. */}
                {runway.map((t, i) => (
                  <li key={t.id} className="relative flex gap-3 pb-1.5 last:pb-0">
                    <div className="relative flex w-[62px] shrink-0 flex-col items-end pt-2.5">
                      <span
                        className={cn(
                          "mono text-[11px] font-medium leading-none",
                          t.overdue ? "text-orange" : t.priority <= 1 ? "text-ink" : "text-muted",
                        )}
                      >
                        {t.time_label}
                      </span>
                    </div>
                    <div className="relative flex w-3 shrink-0 justify-center">
                      <span
                        className={cn(
                          "relative z-10 mt-[15px] h-2.5 w-2.5 rounded-full border-2 border-surface",
                          t.overdue ? "bg-orange" : t.priority === 0 ? "bg-orange" : t.priority === 1 ? "bg-amber" : t.priority === 2 ? "bg-pine" : "bg-line-strong",
                        )}
                      />
                      {i < runway.length - 1 ? <span className="absolute bottom-[-12px] top-[21px] w-px bg-line" aria-hidden /> : null}
                    </div>
                    <div className="min-w-0 flex-1">
                      <TaskRow task={t} dense selectable={false} />
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {/* High priority */}
          <section className="card p-4" aria-label="High priority">
            <SectionHeading
              title="High-priority track"
              className="mb-2.5"
              action={
                <Link href="/high-priority" className="inline-flex items-center gap-1 text-[12.5px] font-medium text-orange hover:underline">
                  View all <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              }
            />
            {highPriority.length === 0 ? (
              <p className="text-[13px] text-muted">Nothing is rated high priority right now. New urgent work will show up here automatically.</p>
            ) : (
              <div className="space-y-1.5">
                {highPriority.slice(0, 4).map((t) => (
                  <TaskRow key={t.id} task={t} dense />
                ))}
              </div>
            )}
          </section>

          {/* Inbox + upcoming preview */}
          <div className="grid gap-4 md:grid-cols-2">
            <section className="card p-4" aria-label="Inbox">
              <SectionHeading
                title="Inbox"
                className="mb-2.5"
                action={<span className="mono text-[11px] text-muted">{c.inbox} waiting</span>}
              />
              {inbox.length === 0 ? (
                <p className="text-[13px] text-muted">Inbox zero — everything captured has a date or a plan.</p>
              ) : (
                <div className="space-y-1.5">
                  {inbox.slice(0, 3).map((t) => (
                    <TaskRow key={t.id} task={t} dense />
                  ))}
                </div>
              )}
              <Link href="/inbox" className="mt-3 inline-flex items-center gap-1 text-[12.5px] font-medium text-orange hover:underline">
                <Inbox className="h-3.5 w-3.5" /> Open inbox <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </section>

            <section className="card p-4" aria-label="Upcoming">
              <SectionHeading
                title="Upcoming"
                className="mb-2.5"
                action={<span className="mono text-[11px] text-muted">{c.upcoming} scheduled</span>}
              />
              {upcoming.length === 0 ? (
                <p className="text-[13px] text-muted">Nothing scheduled for tomorrow or later yet.</p>
              ) : (
                <div className="space-y-1.5">
                  {upcoming.slice(0, 3).map((t) => (
                    <TaskRow key={t.id} task={t} dense />
                  ))}
                </div>
              )}
              <Link href="/upcoming" className="mt-3 inline-flex items-center gap-1 text-[12.5px] font-medium text-orange hover:underline">
                <Clock className="h-3.5 w-3.5" /> Look ahead <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </section>
          </div>
        </div>

        {/* Right rail */}
        <div className="space-y-3">
          <SuggestedDueCard />

          {/* Best next tasks, in the order set by the priority engine */}
          <section className="card p-4" aria-label="Top ranked">
            <SectionHeading title="Top ranked" className="mb-2.5" />
            {topRanked.length === 0 ? (
              <p className="text-[13px] text-muted">Add a task and the priority engine will start ranking.</p>
            ) : (
              <ol className="space-y-2">
                {topRanked.slice(0, 6).map((t, i) => {
                  const meta = priorityMeta(t.priority);
                  return (
                    <li key={t.id}>
                      <button
                        type="button"
                        onClick={() => openTask(t.id)}
                        className="flex w-full items-start gap-2.5 rounded-lg px-1 py-1 text-left transition-colors hover:bg-surface-2"
                      >
                        <span className="mono w-5 shrink-0 pt-0.5 text-[11px] text-muted">{String(i + 1).padStart(2, "0")}</span>
                        <span className="min-w-0 flex-1">
                          <span className="line-clamp-2 text-[13px] font-medium leading-snug text-ink">{t.title}</span>
                          <span className="mt-0.5 flex items-center gap-2 text-[11px] text-muted">
                            <PriorityTicks priority={t.priority} />
                            <span className={cn("mono font-medium", meta.color)}>{meta.code}</span>
                            {t.due_at ? <span>{formatDue(t.due_at, { compact: true })}</span> : <span>No date</span>}
                            {t.blocked ? <span className="text-amber">· blocked</span> : null}
                          </span>
                        </span>
                        {t.priority_score !== null ? (
                          <span className="mono shrink-0 rounded-full bg-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-2" title="Priority score">
                            {Math.round(t.priority_score)}
                          </span>
                        ) : null}
                      </button>
                    </li>
                  );
                })}
              </ol>
            )}
          </section>

          {/* Seven biggest categories. Each bar shows done, then open tasks. */}
          <section className="card p-4" aria-label="Categories">
            <SectionHeading
              title="Categories"
              className="mb-2.5"
              action={
                <Link href="/categories" className="text-[12px] font-medium text-orange hover:underline">
                  Manage
                </Link>
              }
            />
            {categories.length === 0 ? (
              <p className="text-[13px] text-muted">No categories yet.</p>
            ) : (
              <ul className="space-y-2.5">
                {categories
                  .slice()
                  .sort((a, b) => b.active + b.completed - (a.active + a.completed))
                  .slice(0, 7)
                  .map((cat) => {
                    const totalW = cat.active + cat.completed;
                    return (
                      <li key={cat.id}>
                        <Link href={`/categories/${cat.slug}`} className="group block">
                          <div className="flex items-center justify-between gap-2 text-[12.5px]">
                            <span className="flex min-w-0 items-center gap-1.5">
                              <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: cat.color }} />
                              <span className="truncate text-ink-2 group-hover:text-ink">{cat.name}</span>
                            </span>
                            <span className="mono shrink-0 text-[10.5px] text-muted">
                              {cat.active} open{cat.completed ? ` · ${cat.completed} done` : ""}
                            </span>
                          </div>
                          <div className="mt-1 flex h-1.5 w-full overflow-hidden rounded-full bg-surface-2">
                            <span className="h-full rounded-l-full bg-pine" style={{ width: `${(cat.completed / maxCat) * 100}%` }} />
                            <span className="h-full" style={{ width: `${(cat.active / maxCat) * 100}%`, backgroundColor: cat.color }} />
                          </div>
                          {totalW === 0 ? <span className="sr-only">No tasks</span> : null}
                        </Link>
                      </li>
                    );
                  })}
              </ul>
            )}
          </section>

          {/* Latest entries of the activity log */}
          <section className="card p-4" aria-label="Recent activity">
            <SectionHeading title="Recent activity" className="mb-2.5" />
            {recent.length === 0 ? (
              <p className="text-[13px] text-muted">Activity from your tasks, AI actions and job applications will appear here.</p>
            ) : (
              <ol className="relative space-y-2.5 border-l border-line pl-4">
                {recent.slice(0, 8).map((a) => (
                  <li key={a.id} className="relative">
                    <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full border-2 border-surface bg-line-strong" />
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="truncate text-[12.5px] font-medium text-ink-2">{humanizeAction(a.action)}</span>
                      <span className="mono shrink-0 text-[10px] text-muted">{relativeTime(a.created_at)}</span>
                    </div>
                    <p className="line-clamp-2 text-[12px] leading-snug text-muted">
                      {a.task_title}
                      {a.detail ? ` — ${a.detail}` : ""}
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
