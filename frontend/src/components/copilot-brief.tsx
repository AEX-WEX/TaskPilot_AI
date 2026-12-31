"use client";

/**
 * Short "how is my day" card at the top of the dashboard page.
 * The text comes ready-made from the /dashboard response (copilot_brief); this file only shows it.
 */

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Sparkles } from "lucide-react";
import type { Dashboard } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui";

// Colour of the bar on the left, by the tone the backend picked.
const TONE_STYLES: Record<string, { bar: string }> = {
  urgent: { bar: "bg-orange" },
  focus: { bar: "bg-amber" },
  clear: { bar: "bg-pine" },
};

/** The card. Shows a placeholder while loading or when there is no brief yet. */
export function CopilotBrief({ brief, loading }: { brief?: Dashboard["copilot_brief"]; loading?: boolean }) {
  const qc = useQueryClient();
  const [refreshing, setRefreshing] = React.useState(false);
  const tone = TONE_STYLES[brief?.tone ?? "clear"] ?? TONE_STYLES.clear;

  /** Loads the whole dashboard again, because the brief is part of it. */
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
    <section className="card relative overflow-hidden py-3 pl-5 pr-3" aria-label="Copilot brief">
      <span className={cn("absolute inset-y-0 left-0 w-[3px]", tone.bar)} aria-hidden />
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="font-display text-[17px] font-medium leading-snug tracking-[-0.01em] text-ink">{brief.headline}</h2>
          <p className="mt-0.5 text-[12.5px] leading-relaxed text-ink-2">{brief.summary}</p>
        </div>
        <Badge tone={brief.used_ai ? "aster" : "pine"} className="mt-1 hidden shrink-0 !py-0 !text-[10px] sm:inline-flex">
          <Sparkles className="h-2.5 w-2.5" />
          {brief.used_ai ? `AI · ${brief.provider}` : "Built-in rules"}
        </Badge>
        <button
          type="button"
          onClick={() => void refresh()}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-2 hover:text-ink"
          aria-label="Refresh brief"
          title="Refresh brief"
        >
          <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
        </button>
      </div>
    </section>
  );
}
