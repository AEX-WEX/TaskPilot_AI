"use client";

/**
 * Month view of tasks by due date. Used by the calendar page and by the calendar mode of TaskWorkspace.
 * It gets the tasks from its parent and loads nothing itself. Days are in the browser's time zone.
 */

import * as React from "react";
import {
  addMonths,
  eachDayOfInterval,
  endOfMonth,
  endOfWeek,
  format,
  isSameDay,
  isSameMonth,
  parseISO,
  startOfMonth,
  startOfWeek,
} from "date-fns";
import { ChevronLeft, ChevronRight } from "lucide-react";
import type { Task } from "@/lib/types";
import { cn, priorityMeta } from "@/lib/utils";
import { WEEKDAYS } from "@/lib/constants";
import { Button } from "@/components/ui";

/** Local date as text, used to match tasks to days. */
function dayKey(d: Date): string {
  return format(d, "yyyy-MM-dd");
}

/** `initialMonth` sets the first month shown (the tests use it to be independent of today's date). */
export function MonthCalendar({
  tasks,
  onOpenTask,
  initialMonth,
  className,
}: {
  tasks: Task[];
  onOpenTask?: (id: string) => void;
  initialMonth?: Date;
  className?: string;
}) {
  const [month, setMonth] = React.useState<Date>(() => startOfMonth(initialMonth ?? new Date()));

  // Whole weeks, Sunday first, so days of the previous and next month fill the gaps.
  const days = React.useMemo(() => {
    const start = startOfWeek(startOfMonth(month), { weekStartsOn: 0 });
    const end = endOfWeek(endOfMonth(month), { weekStartsOn: 0 });
    return eachDayOfInterval({ start, end });
  }, [month]);

  // Tasks by day. Inside a day, higher priority first, then earlier time.
  const byDay = React.useMemo(() => {
    const map = new Map<string, Task[]>();
    for (const t of tasks) {
      if (!t.due_at) continue;
      const d = parseISO(t.due_at);
      if (Number.isNaN(d.getTime())) continue;
      const key = dayKey(d);
      const list = map.get(key);
      if (list) list.push(t);
      else map.set(key, [t]);
    }
    for (const list of map.values()) {
      list.sort((a, b) => a.priority - b.priority || (a.due_at || "").localeCompare(b.due_at || ""));
    }
    return map;
  }, [tasks]);

  const today = new Date();
  const undated = tasks.filter((t) => !t.due_at).length;
  const scheduledThisMonth = tasks.filter((t) => t.due_at && isSameMonth(parseISO(t.due_at), month)).length;

  return (
    <div className={cn("card overflow-hidden", className)}>
      {/* Month name and navigation */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
        <div className="flex items-center gap-2">
          <h2 className="font-display text-[22px] leading-none tracking-[-0.01em] text-ink">{format(month, "MMMM yyyy")}</h2>
          <span className="mono hidden text-[11px] text-muted sm:inline">{scheduledThisMonth} scheduled</span>
        </div>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="xs" onClick={() => setMonth(startOfMonth(new Date()))}>
            Today
          </Button>
          <button
            type="button"
            aria-label="Previous month"
            onClick={() => setMonth((m) => addMonths(m, -1))}
            className="flex h-8 w-8 items-center justify-center rounded-full border border-line bg-surface text-ink-2 hover:bg-surface-2 hover:text-ink"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <button
            type="button"
            aria-label="Next month"
            onClick={() => setMonth((m) => addMonths(m, 1))}
            className="flex h-8 w-8 items-center justify-center rounded-full border border-line bg-surface text-ink-2 hover:bg-surface-2 hover:text-ink"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Weekday names */}
      <div className="grid grid-cols-7 border-b border-line bg-surface-2/50">
        {WEEKDAYS.map((d) => (
          <div key={d} className="eyebrow !mb-0 px-2 py-2 text-center !text-[10px]">
            {d}
          </div>
        ))}
      </div>

      {/* Days, each with up to 3 tasks */}
      <div className="grid grid-cols-7">
        {days.map((day) => {
          const key = dayKey(day);
          const list = byDay.get(key) ?? [];
          const inMonth = isSameMonth(day, month);
          const isToday = isSameDay(day, today);
          const visible = list.slice(0, 3);
          return (
            <div
              key={key}
              className={cn(
                "min-h-[96px] border-b border-r border-line p-1.5 last:border-r-0 sm:min-h-[116px]",
                !inMonth && "bg-surface-2/40",
              )}
            >
              <div className="mb-1 flex items-center justify-between px-0.5">
                <span
                  className={cn(
                    "mono inline-flex h-5 min-w-5 items-center justify-center rounded-full text-[11px]",
                    isToday ? "bg-orange px-1.5 font-semibold text-white" : inMonth ? "text-ink-2" : "text-muted/50",
                  )}
                >
                  {format(day, "d")}
                </span>
                {list.length > 3 ? <span className="mono text-[10px] text-muted">+{list.length - 3}</span> : null}
              </div>
              <div className="space-y-1">
                {visible.map((t) => {
                  const meta = priorityMeta(t.priority);
                  const done = t.status === "completed";
                  return (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => onOpenTask?.(t.id)}
                      title={`${meta.code} · ${t.title}`}
                      className={cn(
                        "flex w-full items-center gap-1.5 rounded-md border border-transparent px-1 py-0.5 text-left text-[11.5px] leading-tight transition-colors hover:border-line-strong hover:bg-surface",
                        done ? "text-muted line-through" : "text-ink",
                        !inMonth && "opacity-60",
                      )}
                    >
                      <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: meta.hex }} />
                      <span className="truncate">{t.title}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>

      {/* Tasks without a due date can't be placed, so say how many are missing */}
      {undated > 0 ? (
        <div className="border-t border-line bg-surface-2/40 px-4 py-2 text-[12px] text-muted">
          {undated} task{undated === 1 ? "" : "s"} in this view have no due date, so they don&apos;t appear on the calendar.
        </div>
      ) : null}
    </div>
  );
}
