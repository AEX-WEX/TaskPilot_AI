"use client";

import * as React from "react";
import { CalendarDays, Plus, Wand2 } from "lucide-react";
import { useTasks } from "@/lib/hooks";
import { errorMessage } from "@/lib/api";
import { formatDue } from "@/lib/utils";
import { Button, EmptyState, ErrorState, PriorityTicks, Skeleton } from "@/components/ui";
import { PageHeader } from "@/components/page-header";
import { MonthCalendar } from "@/components/month-calendar";
import { useUI } from "@/stores/ui";

export default function CalendarPage() {
  const query = useTasks({ view: "all", limit: 500, sort: "due" });
  const openTask = useUI((s) => s.openTask);
  const setQuickAddOpen = useUI((s) => s.setQuickAddOpen);

  const items = query.data?.items ?? [];
  const undated = React.useMemo(() => items.filter((t) => !t.due_at), [items]);

  return (
    <div>
      <PageHeader
        eyebrow="Month at a glance"
        title="Calendar"
        description="Every open task with a deadline, laid out by day. Click any task to open it; undated work sits below the grid, ready to schedule."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => setQuickAddOpen(true, "task")}>
              <Plus className="h-3.5 w-3.5" /> New task
            </Button>
            <Button variant="signal" size="sm" onClick={() => setQuickAddOpen(true, "capture")}>
              <Wand2 className="h-3.5 w-3.5" /> Quick capture
            </Button>
          </>
        }
      />

      {query.isLoading ? (
        <Skeleton className="h-[560px] rounded-2xl" />
      ) : query.isError ? (
        <ErrorState message={errorMessage(query.error)} onRetry={() => void query.refetch()} />
      ) : (
        <>
          <MonthCalendar tasks={items} onOpenTask={openTask} />

          <section className="mt-5" aria-label="Unscheduled tasks">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="font-display text-[20px] tracking-[-0.01em] text-ink">Undated work</h2>
              <span className="mono text-[11px] text-muted">{undated.length} task{undated.length === 1 ? "" : "s"}</span>
            </div>
            {undated.length === 0 ? (
              <EmptyState
                icon={<CalendarDays className="h-5 w-5" />}
                title="Everything has a date"
                description="Nice — no open tasks are waiting to be scheduled."
                className="!py-8"
              />
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {undated.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => openTask(t.id)}
                    className="inline-flex max-w-full items-center gap-2 rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] text-ink transition-colors hover:border-line-strong hover:bg-surface-2"
                    title={t.suggested_due_at ? `Suggested: ${formatDue(t.suggested_due_at)}` : "No due date"}
                  >
                    <PriorityTicks priority={t.priority} />
                    <span className="max-w-[260px] truncate">{t.title}</span>
                    {t.suggested_due_at ? <span className="mono shrink-0 text-[10px] text-amber">suggested {formatDue(t.suggested_due_at, { compact: true })}</span> : null}
                  </button>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
