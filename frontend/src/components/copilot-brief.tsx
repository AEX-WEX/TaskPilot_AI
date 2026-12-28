"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ListChecks, RefreshCw, Sparkles } from "lucide-react";
import type { Dashboard } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Badge, Button } from "@/components/ui";

const TONE_STYLES: Record<string, { bar: string; chip: string; label: string }> = {
  urgent: { bar: "bg-orange", chip: "bg-orange-soft text-orange", label: "Needs attention" },
  focus: { bar: "bg-amber", chip: "bg-amber-soft text-amber", label: "Focus day" },
  clear: { bar: "bg-pine", chip: "bg-pine-soft text-pine", label: "Clear runway" },
};

export function CopilotBrief({ brief, loading }: { brief?: Dashboard["copilot_brief"]; loading?: boolean }) {
  const router = useRouter();
  const qc = useQueryClient();
  const [refreshing, setRefreshing] = React.useState(false);
  const tone = TONE_STYLES[brief?.tone ?? "clear"] ?? TONE_STYLES.clear;

  async function refresh() {
    setRefreshing(true);
    try {
      await qc.invalidateQueries({ queryKey: ["dashboard"] });
      await qc.refetchQueries({ queryKey: ["dashboard"] });
    } finally {
      setRefreshing(false);
    }
  }

  if (loading || !brief) {
    return (
      <section className="card relative overflow-hidden p-5">
        <div className="animate-pulse space-y-3">
          <div className="h-3 w-24 rounded bg-surface-2" />
          <div className="h-7 w-2/3 rounded bg-surface-2" />
          <div className="h-4 w-full rounded bg-surface-2" />
          <div className="h-4 w-5/6 rounded bg-surface-2" />
        </div>
      </section>
    );
  }

  return (
    <section className="card relative overflow-hidden p-5 sm:p-6" aria-label="Copilot brief">
      <span className={cn("absolute inset-y-0 left-0 w-[3px]", tone.bar)} aria-hidden />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-2">
          <span className="eyebrow">Copilot Brief</span>
          <Badge tone={brief.used_ai ? "aster" : "pine"} className="!py-0 !text-[10px]">
            <Sparkles className="h-2.5 w-2.5" />
            {brief.used_ai ? `AI · ${brief.provider}` : "Built-in rules"}
          </Badge>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => void refresh()}
            className="flex h-7 w-7 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-2 hover:text-ink"
            aria-label="Refresh brief"
            title="Refresh brief"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
          </button>
        </div>
      </div>

      <h2 className="mt-3 max-w-2xl font-display text-[26px] font-medium leading-[1.12] tracking-[-0.015em] text-ink sm:text-[30px]">
        {brief.headline}
      </h2>
      <p className="mt-2 max-w-2xl text-[14px] leading-relaxed text-ink-2">{brief.summary}</p>

      {brief.bullets?.length ? (
        <ul className="mt-4 grid gap-1.5 sm:grid-cols-2">
          {brief.bullets.map((b, i) => (
            <li key={i} className="flex items-start gap-2 text-[13px] leading-snug text-ink-2">
              <span className={cn("mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full", tone.bar)} />
              <span>{b}</span>
            </li>
          ))}
        </ul>
      ) : null}

      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Button variant="signal" size="sm" onClick={() => router.push("/assistant?prompt=" + encodeURIComponent("Plan the rest of my day"))}>
          <ListChecks className="h-3.5 w-3.5" /> Plan my day
        </Button>
        <Button variant="outline" size="sm" onClick={() => router.push("/assistant?prompt=" + encodeURIComponent("What should I focus on right now?"))}>
          What should I focus on? <ArrowRight className="h-3.5 w-3.5" />
        </Button>
        <span className="mono ml-auto hidden text-[10.5px] uppercase tracking-[0.12em] text-muted sm:inline">
          {tone.label}
        </span>
      </div>
    </section>
  );
}
