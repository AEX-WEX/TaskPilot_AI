"use client";

/**
 * Bell in the top bar: unread count, the list of notifications, and optional browser notifications.
 * The backend creates the notifications; useNotifications asks for new ones every minute.
 */

import * as React from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Bell, BellRing, Check, CheckCheck } from "lucide-react";
import { api } from "@/lib/api";
import { useNotifications, usePreferences } from "@/lib/hooks";
import { cn, relativeTime } from "@/lib/utils";
import { Button } from "@/components/ui";
import { Popover } from "@/components/ui/overlays";

// localStorage key with the ids already shown as browser notifications, so each one pops up once per browser.
const SEEN_KEY = "taskpilot:seen-notifications";

/** Bell button with its popover. Browser notifications need both the browser permission and the user's setting. */
export function NotificationsBell() {
  const router = useRouter();
  const qc = useQueryClient();
  const notifs = useNotifications();
  const prefs = usePreferences();
  const [open, setOpen] = React.useState(false);
  const [permission, setPermission] = React.useState<NotificationPermission | "unsupported">("default");

  // Permission is only known in the browser, so read it after the first render.
  React.useEffect(() => {
    if (typeof window === "undefined") return;
    if (!("Notification" in window)) setPermission("unsupported");
    else setPermission(Notification.permission);
  }, []);

  // Surface new unread notifications as browser notifications when permitted.
  React.useEffect(() => {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    if (Notification.permission !== "granted" || !prefs.data?.browser_notifications) return;
    const items = notifs.data?.items;
    if (!items?.length) return;
    let seen: string[] = [];
    try {
      seen = JSON.parse(window.localStorage.getItem(SEEN_KEY) || "[]");
    } catch {
      seen = [];
    }
    const fresh = items.filter((n) => !n.read_at && !seen.includes(n.id));
    if (seen.length === 0 && fresh.length > 0) {
      // First load after enabling: mark existing items as seen without firing a burst.
      window.localStorage.setItem(SEEN_KEY, JSON.stringify(items.map((n) => n.id).slice(0, 100)));
      return;
    }
    // At most 3 at once. All fresh ones are marked as seen below, so the rest only appear in the list.
    for (const n of fresh.slice(0, 3)) {
      try {
        const note = new Notification(n.title, { body: n.body, tag: n.id });
        note.onclick = () => {
          window.focus();
          if (n.link) router.push(n.link);
        };
      } catch {
        /* some browsers (e.g. headless) disallow constructing notifications */
      }
    }
    if (fresh.length) {
      // Keep only the latest ids, so the saved list can't grow without end.
      window.localStorage.setItem(SEEN_KEY, JSON.stringify([...seen, ...fresh.map((n) => n.id)].slice(-150)));
    }
  }, [notifs.data, prefs.data?.browser_notifications, router]);

  const unread = notifs.data?.unread_count ?? 0;
  const items = notifs.data?.items ?? [];

  // A failed request is ignored on purpose: the reload then simply shows the item as unread again.
  async function markRead(id: string) {
    await api.post(`/notifications/${id}/read`).catch(() => undefined);
    qc.invalidateQueries({ queryKey: ["notifications"] });
  }

  async function markAll() {
    await api.post("/notifications/read-all").catch(() => undefined);
    qc.invalidateQueries({ queryKey: ["notifications"] });
  }

  /** Asks the browser for permission. Must be called from a click, or browsers may refuse. */
  async function requestPermission() {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    const result = await Notification.requestPermission();
    setPermission(result);
  }

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="end"
      className="w-[min(380px,calc(100vw-24px))] !p-0"
      trigger={
        <button
          type="button"
          aria-label={`Notifications${unread ? ` (${unread} unread)` : ""}`}
          className="relative flex h-9 w-9 items-center justify-center rounded-full border border-line bg-surface text-ink-2 transition-colors hover:bg-surface-2 hover:text-ink"
        >
          {unread > 0 ? <BellRing className="h-[17px] w-[17px]" /> : <Bell className="h-[17px] w-[17px]" />}
          {unread > 0 ? (
            <span className="mono absolute -right-0.5 -top-0.5 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-orange px-1 text-[10px] font-semibold text-white">
              {unread > 99 ? "99+" : unread}
            </span>
          ) : null}
        </button>
      }
    >
      {/* Title and "mark all read" */}
      <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
        <div>
          <div className="eyebrow">Notifications</div>
          <p className="text-[13px] font-medium text-ink">
            {unread > 0 ? `${unread} unread` : "You're all caught up"}
          </p>
        </div>
        {unread > 0 ? (
          <Button variant="ghost" size="xs" onClick={markAll}>
            <CheckCheck className="h-3.5 w-3.5" /> Mark all read
          </Button>
        ) : null}
      </div>

      {/* Offer to turn on browser notifications, until allowed */}
      {permission !== "granted" && permission !== "unsupported" ? (
        <div className="flex items-center gap-2 border-b border-line bg-surface-2/70 px-3.5 py-2.5">
          <BellRing className="h-3.5 w-3.5 shrink-0 text-orange" />
          <p className="flex-1 text-[12px] leading-snug text-ink-2">Get deadline reminders even when this tab is in the background.</p>
          <Button variant="outline" size="xs" onClick={requestPermission}>
            Enable
          </Button>
        </div>
      ) : null}

      {/* The list */}
      <div className="max-h-[380px] overflow-y-auto p-1.5">
        {items.length === 0 ? (
          <div className="px-3 py-8 text-center text-[13px] text-muted">
            Reminders for due tasks, follow-ups and daily briefs will show up here.
          </div>
        ) : (
          items.map((n) => (
            <button
              key={n.id}
              type="button"
              onClick={() => {
                if (!n.read_at) void markRead(n.id);
                setOpen(false);
                // Only follow links inside the app.
                if (n.link && n.link.startsWith("/")) router.push(n.link);
              }}
              className={cn(
                "flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors hover:bg-surface-2",
                !n.read_at && "bg-orange-soft/35",
              )}
            >
              <span className={cn("mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full", n.read_at ? "bg-line-strong" : "bg-orange")} />
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-[13px] font-medium text-ink">{n.title}</span>
                  <span className="mono shrink-0 text-[10.5px] text-muted">{relativeTime(n.created_at)}</span>
                </span>
                <span className="mt-0.5 line-clamp-2 block text-[12px] leading-snug text-muted">{n.body}</span>
              </span>
              {n.read_at ? <Check className="mt-1 h-3 w-3 shrink-0 text-muted/60" /> : null}
            </button>
          ))
        )}
      </div>
    </Popover>
  );
}
