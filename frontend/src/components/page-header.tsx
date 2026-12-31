"use client";

/** Title area at the top of a page, so all pages look the same. Also a loading placeholder for a whole page. */

import * as React from "react";
import { cn } from "@/lib/utils";

/** `actions` are buttons on the right. `children` go below the title row. */
export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  children,
  className,
}: {
  eyebrow?: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("mb-4", className)}>
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 max-w-2xl">
          {eyebrow ? <div className="eyebrow mb-1">{eyebrow}</div> : null}
          <h1 className="font-display text-[clamp(22px,2.2vw,27px)] font-medium leading-[1.15] tracking-[-0.02em] text-ink">{title}</h1>
          {description ? <p className="mt-0.5 text-[13px] leading-snug text-muted">{description}</p> : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {children}
    </header>
  );
}

/** Grey placeholder with the rough shape of a page. */
export function PageSkeleton() {
  return (
    <div className="animate-pulse space-y-4" aria-hidden>
      <div className="h-3 w-20 rounded bg-surface-2" />
      <div className="h-9 w-72 rounded-lg bg-surface-2" />
      <div className="h-4 w-96 max-w-full rounded bg-surface-2" />
      <div className="mt-8 grid gap-4 lg:grid-cols-2">
        <div className="h-36 rounded-2xl bg-surface-2" />
        <div className="h-36 rounded-2xl bg-surface-2" />
      </div>
      <div className="h-64 rounded-2xl bg-surface-2" />
    </div>
  );
}
