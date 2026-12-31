/**
 * Analytics page (/analytics): summary text, key numbers and charts about the user's tasks.
 * The backend calculates every number, using the account's timezone. A model is only called when the user
 * presses "Summarise with AI"; if that fails, the API answers with its built-in summary instead.
 */
"use client";

import * as React from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip as RTooltip,
  XAxis,
  YAxis,
} from "recharts";
import { format, parseISO } from "date-fns";
import { BarChart3, CheckCircle2, Clock, Flame, Sparkles, Target, TrendingUp } from "lucide-react";
import { errorMessage } from "@/lib/api";
import { useAnalytics, useSummary } from "@/lib/hooks";
import { cn, formatMinutes, relativeTime } from "@/lib/utils";
import { Badge, Button, ErrorState, SectionHeading, Segmented, Skeleton } from "@/components/ui";
import { PageHeader } from "@/components/page-header";

// Length of the analytics window in days. Kept as strings because the segmented control works with strings.
const PERIODS = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
  { value: "180", label: "6 months" },
];

// Period of the summary text, separate from the window above. For "month" the API uses the last 30 days.
const SUMMARY_PERIODS: { value: "day" | "week" | "month"; label: string }[] = [
  { value: "day", label: "Today" },
  { value: "week", label: "This week" },
  { value: "month", label: "This month" },
];

/** Formats a rate as a percentage. Accepts a fraction (0.42) or a ready percentage (42); no value gives a dash. */
function pct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const n = v <= 1 ? v * 100 : v;
  return `${Math.round(n)}%`;
}

/** Tooltip shared by both charts. The chart library passes these props in when the pointer moves. */
function ChartTip({ active, payload, label }: { active?: boolean; payload?: Array<{ name?: string; value?: number | string; color?: string }>; label?: string | number }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-xl border border-line-strong bg-surface px-3 py-2 text-[12px] shadow-[var(--shadow-pop)]">
      <div className="mono mb-1 text-[10.5px] uppercase tracking-wider text-muted">{label}</div>
      {payload.map((p, i) => (
        <div key={i} className="flex items-center gap-2">
          <span className="h-2 w-2 rounded-full" style={{ backgroundColor: p.color }} />
          <span className="text-ink-2">{p.name}</span>
          <span className="mono ml-auto font-semibold text-ink">{p.value}</span>
        </div>
      ))}
    </div>
  );
}

/** One key-number card at the top of the page. */
function Stat({ icon, label, value, hint, tone = "default" }: { icon: React.ReactNode; label: string; value: React.ReactNode; hint?: string; tone?: "default" | "orange" | "pine" | "amber" }) {
  return (
    <div className="card p-4">
      <div className="flex items-center justify-between">
        <span className="eyebrow !mb-0 !text-[10px]">{label}</span>
        <span
          className={cn(
            "flex h-7 w-7 items-center justify-center rounded-full [&_svg]:h-3.5 [&_svg]:w-3.5",
            tone === "orange" ? "bg-orange-soft text-orange" : tone === "pine" ? "bg-pine-soft text-pine" : tone === "amber" ? "bg-amber-soft text-amber" : "bg-surface-2 text-ink-2",
          )}
        >
          {icon}
        </span>
      </div>
      <div className={cn("mt-2 font-display text-[28px] font-medium leading-none tracking-[-0.02em]", tone === "orange" ? "text-orange" : "text-ink")}>{value}</div>
      {hint ? <div className="mt-1.5 text-[11.5px] leading-snug text-muted">{hint}</div> : null}
    </div>
  );
}

export default function AnalyticsPage() {
  const [days, setDays] = React.useState("30");
  const [period, setPeriod] = React.useState<"day" | "week" | "month">("week");
  // AI is off until asked for, so opening the page never waits for a model.
  const [wantAi, setWantAi] = React.useState(false);
  const analytics = useAnalytics(Number(days));
  const summary = useSummary(period, wantAi);
  const a = analytics.data;

  // If the AI request itself fails, go back to the built-in summary instead of leaving an error on screen.
  React.useEffect(() => {
    if (!wantAi) return;
    if (summary.isError) setWantAi(false);
  }, [summary.isError, wantAi]);

  // Chart rows. Memoised so the charts are not handed new data on every render.
  const daily = React.useMemo(
    () =>
      (a?.daily ?? []).map((d) => ({
        ...d,
        label: format(parseISO(d.date), "d MMM"),
        short: format(parseISO(d.date), "d"),
      })),
    [a?.daily],
  );
  const priorityData = React.useMemo(
    () =>
      (a?.by_priority ?? []).map((p) => ({
        code: p.code,
        label: p.label,
        Active: p.active,
        Completed: p.completed,
      })),
    [a?.by_priority],
  );
  // Tallest bar of the hour chart. At least 1, so an empty chart does not divide by zero.
  const hourMax = Math.max(1, ...(a?.by_hour ?? []));

  return (
    <div>
      <PageHeader
        eyebrow="Insights from real activity"
        title="Analytics"
        description="Every number here is computed from your tasks and completion history — no invented metrics. Use it to see where work piles up and what actually gets finished."
        actions={
          <Segmented value={days} onChange={setDays} ariaLabel="Analytics period" options={PERIODS} />
        }
      />

      {analytics.isLoading ? (
        <div className="space-y-4" aria-busy="true">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-28 rounded-2xl" />
            ))}
          </div>
          <Skeleton className="h-44 rounded-2xl" />
          <div className="grid gap-4 xl:grid-cols-2">
            <Skeleton className="h-80 rounded-2xl" />
            <Skeleton className="h-80 rounded-2xl" />
          </div>
        </div>
      ) : analytics.isError || !a ? (
        <ErrorState message={analytics.isError ? errorMessage(analytics.error) : "No analytics data."} onRetry={() => void analytics.refetch()} />
      ) : (
        <div className="space-y-4">
          {/* AI summary */}
          <section className="card p-4 sm:p-5" aria-label="AI summary">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <span className="eyebrow !mb-0">Summary</span>
                <Segmented value={period} onChange={setPeriod} ariaLabel="Summary period" options={SUMMARY_PERIODS} />
              </div>
              <div className="flex items-center gap-2">
                {wantAi ? (
                  <Button variant="ghost" size="xs" onClick={() => setWantAi(false)}>
                    Use built-in summary
                  </Button>
                ) : (
                  <Button variant="outline" size="xs" onClick={() => setWantAi(true)} loading={summary.isFetching}>
                    <Sparkles className="h-3 w-3 text-orange" /> Summarise with AI
                  </Button>
                )}
              </div>
            </div>

            {summary.isLoading || (summary.isFetching && !summary.data) ? (
              <div className="mt-3 space-y-2">
                <Skeleton className="h-6 w-56" />
                <Skeleton className="h-4 w-full" />
                <Skeleton className="h-4 w-4/5" />
              </div>
            ) : summary.isError ? (
              <p className="mt-3 text-[13px] text-danger">{errorMessage(summary.error)}</p>
            ) : summary.data ? (
              <div className="mt-3">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="font-display text-[22px] leading-tight tracking-[-0.01em] text-ink">{summary.data.title}</h2>
                  <Badge tone={summary.data.used_ai ? "aster" : "pine"} className="!text-[10.5px]">
                    <Sparkles className="h-3 w-3" />
                    {summary.data.used_ai ? `AI · ${summary.data.provider}${summary.data.model ? ` · ${summary.data.model}` : ""}` : "Built-in summary"}
                  </Badge>
                </div>
                <p className="mt-1.5 max-w-3xl whitespace-pre-line text-[14px] leading-relaxed text-ink-2">{summary.data.summary}</p>
                {/* AI was asked for but the API had to use its built-in summary: tell the user why. */}
                {!summary.data.used_ai && wantAi ? (
                  <p className="mt-1.5 text-[12px] text-amber">
                    The local model wasn&apos;t available or didn&apos;t return a usable answer, so this is the deterministic summary. Start Ollama and try again.
                  </p>
                ) : null}
                {/* The numbers behind the text. The API's field names are turned into labels. */}
                {Object.keys(summary.data.stats ?? {}).length > 0 ? (
                  <dl className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 border-t border-line pt-3">
                    {Object.entries(summary.data.stats).slice(0, 8).map(([k, v]) => (
                      <div key={k} className="flex items-baseline gap-1.5">
                        <dt className="text-[11.5px] capitalize text-muted">{k.replace(/_/g, " ")}</dt>
                        <dd className="mono text-[12.5px] font-semibold text-ink">{typeof v === "number" ? Math.round(v * 100) / 100 : String(v)}</dd>
                      </div>
                    ))}
                  </dl>
                ) : null}
                <p className="mt-2 text-[11px] text-muted">Generated {relativeTime(summary.data.generated_at)}</p>
              </div>
            ) : null}
          </section>

          {/* Stat cards */}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Stat
              icon={<Target />}
              label="Completion rate"
              value={pct(a.totals.completion_rate)}
              hint={`${a.totals.completed} finished of ${a.totals.completed + a.totals.active} tasks ever created`}
              tone="pine"
            />
            <Stat
              icon={<TrendingUp />}
              label={`Finished in ${days} days`}
              value={a.totals.completed_in_window}
              hint={`${a.totals.created_in_window} created in the same window · ${a.totals.completed_last_7_days} in the last 7 days (prev ${a.totals.completed_previous_7_days})`}
            />
            <Stat
              icon={<Flame />}
              label="Current streak"
              value={`${a.totals.current_streak_days}d`}
              hint={`Longest ${a.totals.longest_streak_days} days · on-time rate ${pct(a.totals.on_time_rate)}`}
              tone={a.totals.current_streak_days > 0 ? "orange" : "default"}
            />
            <Stat
              icon={<Clock />}
              label="Overdue now"
              value={a.totals.overdue}
              hint={
                a.totals.overdue > 0
                  ? `Avg ${a.totals.overdue_avg_days} days late · ${a.totals.active_without_due} open tasks have no date`
                  : `${a.totals.active_without_due} open tasks have no date`
              }
              tone={a.totals.overdue > 0 ? "amber" : "default"}
            />
          </div>

          {/* Daily chart */}
          <section className="card p-4 sm:p-5" aria-label="Daily throughput">
            <SectionHeading
              eyebrow="Momentum"
              title="Created vs completed"
              className="mb-1"
              action={
                <div className="flex items-center gap-3 text-[11.5px] text-muted">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-pine" /> Completed
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-orange" /> Created
                  </span>
                </div>
              }
            />
            <p className="mb-3 text-[12.5px] text-muted">Tasks completed and captured per day over the last {days} days.</p>
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={daily} margin={{ top: 6, right: 8, left: -22, bottom: 0 }}>
                  {/* Fills that fade out below each line */}
                  <defs>
                    <linearGradient id="gDone" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#1F4D3F" stopOpacity={0.32} />
                      <stop offset="100%" stopColor="#1F4D3F" stopOpacity={0.02} />
                    </linearGradient>
                    <linearGradient id="gCreated" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#D9482B" stopOpacity={0.26} />
                      <stop offset="100%" stopColor="#D9482B" stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--color-line)" vertical={false} />
                  <XAxis dataKey="label" tick={{ fontSize: 11, fill: "var(--color-muted)" }} tickLine={false} axisLine={false} minTickGap={24} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "var(--color-muted)" }} tickLine={false} axisLine={false} width={44} />
                  <RTooltip content={<ChartTip />} cursor={{ stroke: "var(--color-line-strong)", strokeDasharray: "3 3" }} />
                  <Area type="monotone" dataKey="completed" name="Completed" stroke="#1F4D3F" strokeWidth={2} fill="url(#gDone)" dot={false} activeDot={{ r: 4 }} />
                  <Area type="monotone" dataKey="created" name="Created" stroke="#D9482B" strokeWidth={2} fill="url(#gCreated)" dot={false} activeDot={{ r: 4 }} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </section>

          <div className="grid gap-4 xl:grid-cols-2">
            {/* Priority chart */}
            <section className="card p-4 sm:p-5" aria-label="By priority">
              <SectionHeading eyebrow="Where the weight sits" title="By priority" className="mb-1" />
              <p className="mb-3 text-[12.5px] text-muted">Open and completed tasks in each priority band.</p>
              <div className="h-[240px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={priorityData} margin={{ top: 6, right: 8, left: -24, bottom: 0 }} barGap={4}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--color-line)" vertical={false} />
                    <XAxis dataKey="code" tick={{ fontSize: 12, fill: "var(--color-ink-2)" }} tickLine={false} axisLine={false} />
                    <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "var(--color-muted)" }} tickLine={false} axisLine={false} width={44} />
                    <RTooltip content={<ChartTip />} cursor={{ fill: "var(--color-surface-2)", opacity: 0.6 }} />
                    <Bar dataKey="Active" fill="#D9482B" radius={[5, 5, 0, 0]} maxBarSize={34} />
                    <Bar dataKey="Completed" fill="#1F4D3F" radius={[5, 5, 0, 0]} maxBarSize={34} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </section>

            {/* Hour distribution */}
            <section className="card p-4 sm:p-5" aria-label="By hour">
              <SectionHeading eyebrow="Rhythm" title="When work gets finished" className="mb-1" />
              <p className="mb-3 text-[12.5px] text-muted">Completed tasks by the hour of completion (your local time).</p>
              <div className="flex h-[150px] items-end gap-[3px]" role="img" aria-label="Bar chart of completions by hour">
                {/* Index = hour of the day. Small counts get a minimum height so they can still be seen. */}
                {(a.by_hour ?? []).map((count, h) => (
                  <div key={h} className="group relative flex h-full flex-1 flex-col justify-end" title={`${String(h).padStart(2, "0")}:00 — ${count} completed`}>
                    <div
                      className={cn("w-full rounded-t-[3px] transition-colors", count > 0 ? "bg-pine/80 group-hover:bg-pine" : "bg-surface-2")}
                      style={{ height: `${count > 0 ? Math.max(6, (count / hourMax) * 100) : 3}%` }}
                    />
                  </div>
                ))}
              </div>
              <div className="mono mt-1.5 flex justify-between text-[10px] text-muted">
                <span>00</span>
                <span>06</span>
                <span>12</span>
                <span>18</span>
                <span>23</span>
              </div>
              {/* Busiest hour. If several hours are equal, the earliest one is named. */}
              {(() => {
                const peak = (a.by_hour ?? []).reduce((best, c, i, arr) => (c > arr[best] ? i : best), 0);
                const peakCount = a.by_hour?.[peak] ?? 0;
                return (
                  <p className="mt-3 text-[12.5px] text-ink-2">
                    {peakCount > 0 ? (
                      <>
                        Your most productive hour is <span className="mono font-semibold text-ink">{String(peak).padStart(2, "0")}:00</span> with {peakCount} completed task
                        {peakCount === 1 ? "" : "s"}.
                      </>
                    ) : (
                      "Complete a few tasks and your peak hours will appear here."
                    )}
                  </p>
                );
              })()}
            </section>
          </div>

          {/* Categories */}
          <section className="card p-4 sm:p-5" aria-label="By category">
            <SectionHeading eyebrow="Balance" title="By category" className="mb-3" action={<BarChart3 className="h-4 w-4 text-muted" />} />
            {a.by_category.length === 0 ? (
              <p className="text-[13px] text-muted">No categories yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] text-left text-[13px]">
                  <thead>
                    <tr className="border-b border-line text-[10.5px] uppercase tracking-[0.12em] text-muted">
                      <th className="py-2 pr-3 font-medium">Category</th>
                      <th className="px-2 py-2 text-right font-medium">Open</th>
                      <th className="px-2 py-2 text-right font-medium">Done</th>
                      <th className="px-2 py-2 text-right font-medium">Overdue</th>
                      <th className="px-2 py-2 text-right font-medium">Rate</th>
                      <th className="px-2 py-2 text-right font-medium">Avg time</th>
                      <th className="w-[26%] py-2 pl-3 font-medium">Mix</th>
                    </tr>
                  </thead>
                  <tbody>
                    {a.by_category
                      // slice() first: sort() changes the array in place, and this one belongs to the query cache.
                      .slice()
                      .sort((x, y) => y.total - x.total)
                      .map((c) => {
                        // Avoids dividing by zero for a category without tasks.
                        const total = Math.max(1, c.total);
                        return (
                          <tr key={c.id} className="border-b border-line/70 last:border-0">
                            <td className="py-2.5 pr-3">
                              <span className="flex items-center gap-2">
                                <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: c.color }} />
                                <span className="font-medium text-ink">{c.name}</span>
                              </span>
                            </td>
                            <td className="mono px-2 py-2.5 text-right text-ink-2">{c.active}</td>
                            <td className="mono px-2 py-2.5 text-right text-pine">{c.completed}</td>
                            <td className={cn("mono px-2 py-2.5 text-right", c.overdue > 0 ? "font-semibold text-orange" : "text-muted")}>{c.overdue}</td>
                            <td className="mono px-2 py-2.5 text-right text-ink-2">{c.total ? pct(c.completion_rate) : "—"}</td>
                            <td className="mono px-2 py-2.5 text-right text-muted">{c.avg_completion_hours !== null && c.avg_completion_hours !== undefined ? formatMinutes(Math.round(c.avg_completion_hours * 60)) : "—"}</td>
                            <td className="py-2.5 pl-3">
                              <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface-2">
                                <span className="h-full bg-pine" style={{ width: `${(c.completed / total) * 100}%` }} />
                                <span className="h-full" style={{ width: `${(c.active / total) * 100}%`, backgroundColor: c.color }} />
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <p className="flex items-center gap-1.5 text-[11.5px] text-muted">
            <CheckCircle2 className="h-3.5 w-3.5" /> Window: {format(parseISO(a.period.from), "d MMM yyyy")} – {format(parseISO(a.period.to), "d MMM yyyy")} · timezone {a.period.timezone}
          </p>
        </div>
      )}
    </div>
  );
}
