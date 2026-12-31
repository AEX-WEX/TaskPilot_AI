"use client";

/**
 * Parts for selecting several items: tick box, "select all" line and the floating action bar.
 * Used by the task lists, the jobs page and the trash page. The selection itself is kept by lib/use-selection.
 */

import * as React from "react";
import { Check, Minus, X } from "lucide-react";
import type { Selection } from "@/lib/use-selection";
import { cn } from "@/lib/utils";

/** Tick box for one item. `mixed` shows a dash, for "some selected". `onToggle` is told if Shift was held, for ranges. */
export function SelectBox({
  checked,
  mixed = false,
  label,
  onToggle,
  className,
}: {
  checked: boolean;
  mixed?: boolean;
  label: string;
  onToggle: (shiftKey: boolean) => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={mixed ? "mixed" : checked}
      aria-label={label}
      onClick={(e) => {
        // The row around it usually opens the item on click, so stop the click here.
        e.stopPropagation();
        onToggle(e.shiftKey);
      }}
      className={cn(
        "flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[6px] border transition-colors",
        checked || mixed ? "border-orange bg-orange text-white" : "border-muted/70 bg-surface text-transparent hover:border-orange",
        className,
      )}
    >
      {mixed ? <Minus className="h-3 w-3" strokeWidth={3} /> : <Check className="h-3 w-3" strokeWidth={3} />}
    </button>
  );
}

/** "Select all" control shown above a list. `total` is the full match count, which can exceed what is loaded. */
export function SelectAllBar({ selection, shown, total = shown, noun }: { selection: Selection; shown: number; total?: number; noun: string }) {
  const label = total > shown ? `Select all ${shown} shown (of ${total})` : `Select all ${shown} ${noun}${shown === 1 ? "" : "s"}`;
  return (
    <div className="mb-2 flex items-center gap-2.5 px-2.5 text-[12.5px] text-ink-2">
      <SelectBox checked={selection.all} mixed={selection.some} label={selection.all ? "Clear selection" : label} onToggle={selection.toggleAll} />
      {/* Mouse shortcut for the tick box. Out of the tab order and hidden from screen readers, because it repeats that control. */}
      <button type="button" tabIndex={-1} aria-hidden onClick={selection.toggleAll} className="font-medium hover:text-ink">
        {selection.count > 0 ? `${selection.count} selected` : label}
      </button>
      {selection.count > 0 ? (
        <span className="hidden text-muted sm:inline">Shift-click selects a range · Esc clears</span>
      ) : null}
    </div>
  );
}

/** Floating toolbar shown while something is selected. */
export function BulkBar({ selection, children }: { selection: Selection; children: React.ReactNode }) {
  if (selection.count === 0) return null;
  return (
    <div className="pointer-events-none fixed bottom-5 left-0 right-[var(--chat-w)] lg:left-[var(--nav-w)] z-40 @container px-4">
      <div role="toolbar" aria-label="Actions for selected items" className="animate-rise pointer-events-auto mx-auto flex w-fit max-w-full items-center gap-1 overflow-x-auto whitespace-nowrap rounded-2xl border border-line-strong bg-ink px-2 py-2 text-paper @min-[520px]:px-3 shadow-[var(--shadow-pop)]">
        <button
          type="button"
          onClick={selection.clear}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-paper/70 hover:bg-paper/15 hover:text-paper"
          aria-label="Clear selection"
        >
          <X className="h-4 w-4" />
        </button>
        <span className="mono shrink-0 px-1 text-[11.5px] font-semibold">
          {selection.count}<span className="sr-only @min-[520px]:not-sr-only"> selected</span>
        </span>
        <span className="mx-0.5 hidden h-5 w-px shrink-0 @min-[520px]:block bg-paper/20" aria-hidden />
        {children}
      </div>
    </div>
  );
}

/** Shows only its icon when the bar is narrow, so everything stays on one line. */
export function BulkButton({ icon, children, onClick, disabled, danger }: { icon: React.ReactNode; children: string; onClick: () => void; disabled?: boolean; danger?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={children}
      className={cn(
        "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-full px-2 text-[12px] font-medium transition-colors disabled:opacity-50 @min-[520px]:px-2.5",
        // The bar uses inverted colours, so the readable red differs per theme.
        danger ? "text-[#FFB4A3] hover:bg-danger/25 dark:text-[#A3261B]" : "text-paper hover:bg-paper/15",
      )}
    >
      {icon}
      <span className="sr-only @min-[720px]:not-sr-only">{children}</span>
    </button>
  );
}

/** Look of the drop-downs inside BulkBar. */
export const BULK_SELECT_CLASS = "!h-7 !w-[66px] @min-[520px]:!w-auto shrink-0 !rounded-full !border-paper/20 !bg-paper/10 !px-2.5 !text-[12px] !text-paper";
