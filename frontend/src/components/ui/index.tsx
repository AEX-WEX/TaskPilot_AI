"use client";

/**
 * Basic building blocks used on every page: buttons, badges, form fields, empty and error states.
 * They only handle looks and accessibility; they load no data. Dialogs, menus and tooltips are in ./overlays.
 * Every component takes `className`, and `cn` lets it override the default styles.
 */

import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-react";
import { cn, priorityMeta } from "@/lib/utils";

// ---------------------------------------------------------------------------
// Button
// ---------------------------------------------------------------------------

export const buttonStyles = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-full font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange/60 focus-visible:ring-offset-2 focus-visible:ring-offset-paper disabled:pointer-events-none disabled:opacity-50 select-none",
  {
    variants: {
      variant: {
        primary: "bg-ink text-paper hover:bg-ink/88",
        signal: "bg-orange text-white hover:brightness-95",
        outline: "border border-line-strong bg-surface text-ink hover:bg-surface-2",
        ghost: "text-ink-2 hover:bg-surface-2 hover:text-ink",
        subtle: "bg-surface-2 text-ink hover:bg-line",
        danger: "bg-danger/10 text-danger border border-danger/25 hover:bg-danger/15",
        pine: "bg-pine text-white hover:brightness-110",
        link: "text-orange underline-offset-4 hover:underline px-0",
      },
      size: {
        xs: "h-7 px-2.5 text-xs",
        sm: "h-8 px-3 text-[13px]",
        md: "h-9 px-4 text-sm",
        lg: "h-11 px-5 text-[15px]",
        icon: "h-8 w-8",
        "icon-sm": "h-7 w-7",
      },
    },
    defaultVariants: { variant: "outline", size: "sm" },
  },
);

// `loading` shows a spinner and also disables the button, which prevents double clicks.
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonStyles> {
  loading?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { className, variant, size, loading, children, disabled, ...props },
  ref,
) {
  return (
    <button ref={ref} className={cn(buttonStyles({ variant, size }), className)} disabled={disabled || loading} {...props}>
      {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : null}
      {children}
    </button>
  );
});

// ---------------------------------------------------------------------------
// Small presentational bits
// ---------------------------------------------------------------------------

export function Kbd({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <kbd
      className={cn(
        "mono inline-flex h-5 min-w-5 items-center justify-center rounded border border-line-strong bg-surface-2 px-1.5 text-[10.5px] text-ink-2",
        className,
      )}
    >
      {children}
    </kbd>
  );
}

/** Small loading spinner. */
export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("h-4 w-4 animate-spin text-muted", className)} aria-hidden />;
}

/** Grey placeholder shown while content loads. */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-lg bg-surface-2", className)} aria-hidden />;
}

/** Small label. `tone` picks the colour. */
export function Badge({
  children,
  className,
  tone = "neutral",
}: {
  children: React.ReactNode;
  className?: string;
  tone?: "neutral" | "orange" | "pine" | "amber" | "slate" | "aster";
}) {
  const tones: Record<string, string> = {
    neutral: "bg-surface-2 text-ink-2 border-line",
    orange: "bg-orange-soft text-orange border-orange/25",
    pine: "bg-pine-soft text-pine border-pine/25",
    amber: "bg-amber-soft text-amber border-amber/25",
    slate: "bg-slate-soft text-slate border-slate/25",
    aster: "bg-aster-soft text-aster border-aster/25",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-4 whitespace-nowrap",
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Priority tick marks — the editorial signature used across rows, headers and sheets. */
export function PriorityTicks({ priority, className, showLabel = false }: { priority: number; className?: string; showLabel?: boolean }) {
  const meta = priorityMeta(priority);
  const filled = 4 - Math.max(0, Math.min(3, priority)); // P0 = 4 ticks, P3 = 1 tick
  return (
    <span className={cn("inline-flex items-center gap-1.5", meta.color, className)} title={`${meta.code} · ${meta.label}`}>
      <span className="inline-flex h-3 items-end gap-[2px]" aria-hidden>
        {/* Four bars of growing height; the ones above the priority level are faded */}
        {[0, 1, 2, 3].map((i) => (
          <span
            key={i}
            className="tick"
            style={{ height: `${5 + i * 2.5}px`, opacity: i < filled ? 1 : 0.22 }}
          />
        ))}
      </span>
      {showLabel ? (
        <span className="mono text-[10.5px] font-medium tracking-wide">
          {meta.code} {meta.label}
        </span>
      ) : null}
    </span>
  );
}

/** Coloured dot of a category. */
export function CategoryDot({ color, className }: { color?: string | null; className?: string }) {
  return <span className={cn("inline-block h-2 w-2 shrink-0 rounded-full", className)} style={{ backgroundColor: color || "#7C7569" }} aria-hidden />;
}

/** Title of a section inside a page. For the page title itself use PageHeader. */
export function SectionHeading({
  eyebrow,
  title,
  action,
  className,
}: {
  eyebrow?: string;
  title: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex items-end justify-between gap-4", className)}>
      <div className="min-w-0">
        {eyebrow ? <div className="eyebrow mb-1">{eyebrow}</div> : null}
        <h2 className="font-display text-[18px] leading-tight tracking-[-0.01em] text-ink">{title}</h2>
      </div>
      {action}
    </div>
  );
}

/** Friendly message for an empty list, with an optional button. */
export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: {
  icon?: React.ReactNode;
  title: string;
  description?: string;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center rounded-2xl border border-dashed border-line-strong/80 px-6 py-12 text-center", className)}>
      {icon ? <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-surface-2 text-ink-2">{icon}</div> : null}
      <p className="font-display text-lg text-ink">{title}</p>
      {description ? <p className="mt-1 max-w-sm text-sm text-muted">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

/** Error box with an optional "Try again" button. */
export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="rounded-2xl border border-danger/30 bg-danger/5 px-5 py-4 text-sm text-danger">
      <p className="font-medium">Something went wrong</p>
      <p className="mt-0.5 text-danger/85">{message}</p>
      {onRetry ? (
        <Button variant="outline" size="xs" className="mt-3" onClick={onRetry}>
          Try again
        </Button>
      ) : null}
    </div>
  );
}

/** Row of options where exactly one is active, e.g. List / Board / Calendar. */
export function Segmented<T extends string>({
  value,
  onChange,
  options,
  className,
  ariaLabel,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: React.ReactNode; title?: string }[];
  className?: string;
  ariaLabel?: string;
}) {
  return (
    <div role="tablist" aria-label={ariaLabel} className={cn("inline-flex rounded-full border border-line bg-surface-2 p-0.5", className)}>
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          role="tab"
          aria-selected={value === opt.value}
          title={opt.title}
          onClick={() => onChange(opt.value)}
          className={cn(
            "inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium transition-colors",
            value === opt.value ? "bg-surface text-ink shadow-sm" : "text-muted hover:text-ink",
          )}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Form controls (light wrappers around native elements for predictable a11y)
// ---------------------------------------------------------------------------

export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...props },
  ref,
) {
  return (
    <input
      ref={ref}
      className={cn(
        "h-9 w-full rounded-lg border border-line bg-surface px-3 text-sm text-ink placeholder:text-muted/80 focus:border-orange/60 focus:outline-none focus:ring-2 focus:ring-orange/15 disabled:opacity-60",
        className,
      )}
      {...props}
    />
  );
});

export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(function Textarea(
  { className, ...props },
  ref,
) {
  return (
    <textarea
      ref={ref}
      className={cn(
        "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-muted/80 focus:border-orange/60 focus:outline-none focus:ring-2 focus:ring-orange/15 disabled:opacity-60",
        className,
      )}
      {...props}
    />
  );
});

/** Native select with its own arrow, because the browser's arrow is switched off. */
export const Select = React.forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(function Select(
  { className, children, ...props },
  ref,
) {
  return (
    <select
      ref={ref}
      className={cn(
        "h-9 w-full appearance-none rounded-lg border border-line bg-surface bg-[length:12px] bg-[right_10px_center] bg-no-repeat px-3 pr-8 text-sm text-ink focus:border-orange/60 focus:outline-none focus:ring-2 focus:ring-orange/15 disabled:opacity-60",
        className,
      )}
      style={{
        backgroundImage:
          "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%237c7569' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")",
      }}
      {...props}
    >
      {children}
    </select>
  );
});

export function Label({ children, className, ...props }: React.LabelHTMLAttributes<HTMLLabelElement>) {
  return (
    <label className={cn("mb-1.5 block text-xs font-medium text-ink-2", className)} {...props}>
      {children}
    </label>
  );
}

/** Label, control and optional hint. `htmlFor` must match the control's id, so the label belongs to it. */
export function Field({
  label,
  hint,
  children,
  className,
  htmlFor,
}: {
  label: string;
  hint?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  htmlFor?: string;
}) {
  return (
    <div className={className}>
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {hint ? <p className="mt-1 text-[11.5px] leading-snug text-muted">{hint}</p> : null}
    </div>
  );
}

/** On/off switch. Always pass `label`: it is the only name screen readers get. */
export function Toggle({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange/50 disabled:opacity-50",
        checked ? "border-pine bg-pine" : "border-line-strong bg-surface-2",
      )}
    >
      <span
        className={cn(
          "inline-block h-3.5 w-3.5 rounded-full bg-white shadow transition-transform",
          checked ? "translate-x-[18px]" : "translate-x-[2px]",
        )}
      />
    </button>
  );
}
