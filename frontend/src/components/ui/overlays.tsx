"use client";

/**
 * Things that open above the page: modal, side sheet, confirm dialog, menu, popover and tooltip.
 * Thin wrappers around Radix UI, which handles focus, the Escape key and screen reader roles.
 * Stacking order, low to high: dialogs and sheet (globals.css), popover, menu, tooltip.
 */

import * as React from "react";
import * as Dialog from "@radix-ui/react-dialog";
import * as AlertDialog from "@radix-ui/react-alert-dialog";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import * as PopoverPrimitive from "@radix-ui/react-popover";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "./index";

// ---------------------------------------------------------------------------
// Modal (centered dialog)
// ---------------------------------------------------------------------------

/** Dialog in the middle of the screen. The top part with the close button is only shown if there is a title or description. */
export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  className,
  eyebrow,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title?: React.ReactNode;
  description?: React.ReactNode;
  children?: React.ReactNode;
  footer?: React.ReactNode;
  className?: string;
  eyebrow?: string;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className={cn("dialog-content", className)} aria-describedby={description ? undefined : undefined}>
          {(title || description) && (
            <div className="flex items-start justify-between gap-4 border-b border-line px-5 pb-3.5 pt-4">
              <div className="min-w-0">
                {eyebrow ? <div className="eyebrow mb-1">{eyebrow}</div> : null}
                {title ? <Dialog.Title className="font-display text-[21px] leading-tight tracking-[-0.01em] text-ink">{title}</Dialog.Title> : null}
                {description ? (
                  <Dialog.Description className="mt-1 text-[13px] leading-snug text-muted">{description}</Dialog.Description>
                ) : null}
              </div>
              <Dialog.Close asChild>
                <button
                  type="button"
                  aria-label="Close"
                  className="-mr-1 -mt-0.5 rounded-full p-1.5 text-muted transition-colors hover:bg-surface-2 hover:text-ink"
                >
                  <X className="h-4 w-4" />
                </button>
              </Dialog.Close>
            </div>
          )}
          <div className="px-5 py-4">{children}</div>
          {footer ? <div className="flex items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</div> : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

// ---------------------------------------------------------------------------
// Sheet (right-hand side panel)
// ---------------------------------------------------------------------------

/** Panel on the right side, used for task and job details. The content brings its own header and close button. */
export function Sheet({
  open,
  onOpenChange,
  children,
  ariaLabel,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: React.ReactNode;
  ariaLabel?: string;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className="sheet-content flex flex-col overflow-hidden" aria-describedby={undefined}>
          {/* Radix needs a title for screen readers; it is not shown */}
          <Dialog.Title className="sr-only">{ariaLabel || "Task details"}</Dialog.Title>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

// ---------------------------------------------------------------------------
// Confirm dialog
// ---------------------------------------------------------------------------

/**
 * "Are you sure?" dialog. It does not close by itself after confirming: the caller closes it when the work is done,
 * so `loading` can be shown meanwhile. A click outside does not close it either.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  destructive = true,
  loading = false,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: React.ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  loading?: boolean;
  onConfirm: () => void | Promise<void>;
}) {
  return (
    <AlertDialog.Root open={open} onOpenChange={onOpenChange}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="overlay" />
        <AlertDialog.Content className="dialog-content !w-[440px] p-5">
          <AlertDialog.Title className="font-display text-[20px] leading-tight text-ink">{title}</AlertDialog.Title>
          {description ? (
            <AlertDialog.Description className="mt-2 text-sm leading-relaxed text-ink-2">{description}</AlertDialog.Description>
          ) : null}
          <div className="mt-5 flex items-center justify-end gap-2">
            <AlertDialog.Cancel asChild>
              <Button variant="outline" size="sm" disabled={loading}>
                {cancelLabel}
              </Button>
            </AlertDialog.Cancel>
            <Button
              variant={destructive ? "danger" : "primary"}
              size="sm"
              loading={loading}
              onClick={() => {
                void onConfirm();
              }}
            >
              {confirmLabel}
            </Button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

// ---------------------------------------------------------------------------
// Dropdown menu
// ---------------------------------------------------------------------------

// `separatorBefore` draws a line above the item. `hint` is small text on the right, e.g. a shortcut key.
export interface MenuItem {
  label: React.ReactNode;
  icon?: React.ReactNode;
  onSelect?: () => void;
  danger?: boolean;
  disabled?: boolean;
  separatorBefore?: boolean;
  hint?: string;
}

/** Drop-down menu. `trigger` must be one element that accepts a ref, such as a button. */
export function Menu({
  trigger,
  items,
  align = "end",
  sideOffset = 6,
  className,
}: {
  trigger: React.ReactNode;
  items: MenuItem[];
  align?: "start" | "center" | "end";
  sideOffset?: number;
  className?: string;
}) {
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger asChild>{trigger}</DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align={align}
          sideOffset={sideOffset}
          className={cn(
            "animate-pop-in z-[80] min-w-[190px] rounded-xl border border-line-strong bg-surface p-1.5 shadow-[var(--shadow-pop)]",
            className,
          )}
        >
          {items.map((item, i) => (
            <React.Fragment key={i}>
              {item.separatorBefore ? <DropdownMenu.Separator className="my-1 h-px bg-line" /> : null}
              <DropdownMenu.Item
                disabled={item.disabled}
                onSelect={(e) => {
                  // This stops Radix from closing the menu after a choice, so it stays open until focus moves or the user clicks elsewhere.
                  e.preventDefault();
                  if (!item.disabled) item.onSelect?.();
                }}
                className={cn(
                  "flex cursor-pointer select-none items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] outline-none transition-colors data-[disabled]:pointer-events-none data-[disabled]:opacity-45",
                  item.danger ? "text-danger data-[highlighted]:bg-danger/10" : "text-ink data-[highlighted]:bg-surface-2",
                )}
              >
                {item.icon ? <span className="flex h-4 w-4 items-center justify-center text-current opacity-80">{item.icon}</span> : null}
                <span className="flex-1">{item.label}</span>
                {item.hint ? <span className="mono text-[10.5px] text-muted">{item.hint}</span> : null}
              </DropdownMenu.Item>
            </React.Fragment>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

// ---------------------------------------------------------------------------
// Popover
// ---------------------------------------------------------------------------

/** Floating box with any content. Leave out `open` to let it handle its own state. */
export function Popover({
  trigger,
  children,
  open,
  onOpenChange,
  align = "end",
  sideOffset = 8,
  className,
}: {
  trigger: React.ReactNode;
  children: React.ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  align?: "start" | "center" | "end";
  sideOffset?: number;
  className?: string;
}) {
  return (
    <PopoverPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <PopoverPrimitive.Trigger asChild>{trigger}</PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align={align}
          sideOffset={sideOffset}
          className={cn(
            "animate-pop-in z-[75] rounded-2xl border border-line-strong bg-surface p-3 shadow-[var(--shadow-pop)] outline-none",
            className,
          )}
        >
          {children}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}

// ---------------------------------------------------------------------------
// Tooltip
// ---------------------------------------------------------------------------

/** Tooltip. `children` must be one element that accepts a ref. Keyboard focus shows it too. */
export function Tip({ label, children, side = "bottom" }: { label: React.ReactNode; children: React.ReactNode; side?: "top" | "bottom" | "left" | "right" }) {
  return (
    <TooltipPrimitive.Root delayDuration={300}>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          sideOffset={6}
          className="z-[90] rounded-md border border-line-strong bg-ink px-2 py-1 text-[11.5px] font-medium text-paper shadow-lg"
        >
          {label}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
