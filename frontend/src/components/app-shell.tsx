"use client";

/**
 * Frame around every signed-in page (used by app/(app)/layout.tsx): side menu, top bar, docked chat and footer.
 * It also mounts the overlays that can open from any page: quick add, command palette, shortcuts and the task sheet.
 * It guards the session: when /auth/me answers 401 it clears cached data and sends the user to /login.
 * Shared open/closed state lives in the zustand stores (stores/ui, stores/chat).
 */

import * as React from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import {
  Archive,
  BarChart3,
  BriefcaseBusiness,
  CalendarClock,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Clock,
  Flame,
  FolderKanban,
  Inbox,
  ListTodo,
  LogOut,
  Menu as MenuIcon,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  Settings,
  Sparkles,
  Sun,
  Trash2,
  SunMoon,
  UserRound,
  Wand2,
  X,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { useAISettings, useCategories, useDashboard, useMe } from "@/lib/hooks";
import { cn, initials } from "@/lib/utils";
import { Button, Spinner } from "@/components/ui";
import { Menu, Tip } from "@/components/ui/overlays";
import { useChatStore } from "@/stores/chat";
import { useUI } from "@/stores/ui";
import { ChatPanel } from "@/components/chat/chat-panel";
import { QuickAdd } from "@/components/quick-add";
import { CommandPalette } from "@/components/command-palette";
import { ShortcutsDialog } from "@/components/shortcuts-dialog";
import { NotificationsBell } from "@/components/notifications-bell";
import { TaskSheet } from "@/components/task-sheet";

/** The paper-plane logo. */
function BrandMark({ className }: { className?: string }) {
  return (
    <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-ink text-paper", className)}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
        <path d="M3 17 21 7l-7 14-2.6-6.2L3 17Z" fill="currentColor" />
      </svg>
    </span>
  );
}

interface NavItem {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  // Count shown next to the label. When the menu is folded it becomes a small dot.
  badge?: number;
  tone?: "orange";
}

/** One menu entry. Folded, it shows only the icon, with the label and count in a tooltip. */
function NavLink({ item, active, folded, onNavigate }: { item: NavItem; active: boolean; folded: boolean; onNavigate?: () => void }) {
  const Icon = item.icon;
  const link = (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      aria-label={folded ? item.label : undefined}
      className={cn(
        "group relative flex h-[31px] items-center gap-2.5 rounded-lg text-[13px] font-medium transition-colors",
        folded ? "justify-center" : "px-2.5",
        active ? "bg-ink text-paper shadow-sm" : "text-ink-2 hover:bg-surface-2 hover:text-ink",
      )}
    >
      <Icon className={cn("h-4 w-4 shrink-0", active ? "text-paper" : "text-muted group-hover:text-ink-2")} />
      {folded ? null : <span className="flex-1 truncate">{item.label}</span>}
      {!item.badge ? null : folded ? (
        <span aria-hidden className={cn("absolute right-1.5 top-1 h-1.5 w-1.5 rounded-full", item.tone === "orange" ? "bg-orange" : "bg-muted")} />
      ) : (
        <span
          className={cn(
            "mono rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none",
            active ? "bg-paper/15 text-paper" : item.tone === "orange" ? "bg-orange-soft text-orange" : "bg-surface-2 text-muted",
          )}
        >
          {item.badge > 99 ? "99+" : item.badge}
        </span>
      )}
    </Link>
  );
  return folded ? <Tip label={item.badge ? `${item.label} (${item.badge})` : item.label} side="right">{link}</Tip> : link;
}

/** A titled part of the menu that can be closed. In the folded menu it is just a divider. */
function NavGroup({ id, label, folded, action, children }: { id: string; label: string; folded: boolean; action?: React.ReactNode; children: React.ReactNode }) {
  const closed = useUI((s) => s.closedGroups.includes(id));
  const toggle = useUI((s) => s.toggleGroup);
  const listId = React.useId();
  if (folded) return <div className="mt-2 space-y-0.5 border-t border-line pt-2">{children}</div>;
  return (
    <div className="mt-3">
      <div className="flex items-center justify-between px-2.5">
        <button type="button" aria-expanded={!closed} aria-controls={listId} onClick={() => toggle(id)} className="eyebrow flex items-center gap-1.5 py-1 hover:text-ink">
          <ChevronRight aria-hidden className={cn("h-3 w-3 transition-transform", !closed && "rotate-90")} /> {label}
        </button>
        {action}
      </div>
      <div id={listId} hidden={closed} className="mt-0.5 space-y-0.5">
        {children}
      </div>
    </div>
  );
}

/** Opens or closes the chat panel. On the full chat page it just moves to the message box. */
// Reads the store directly instead of using hooks, because the global key handler calls it too.
function toggleChat() {
  const { open, setOpen } = useChatStore.getState();
  if (window.location.pathname === "/assistant") useChatStore.setState((s) => ({ focusTick: s.focusTick + 1 }));
  else setOpen(!open);
}

/** Chat entry at the top of the menu. Shows a spinner while a reply is being written, even if the panel is closed. */
function ChatNavButton({ folded, onNavigate }: { folded: boolean; onNavigate?: () => void }) {
  const onPage = usePathname() === "/assistant";
  const open = useChatStore((s) => s.open);
  const working = useChatStore((s) => !!s.sending);
  const button = (
    <button
      type="button"
      onClick={() => {
        onNavigate?.();
        toggleChat();
      }}
      aria-pressed={open || onPage}
      aria-label={folded ? "Chat" : undefined}
      className={cn(
        "group flex h-[34px] w-full items-center gap-2.5 rounded-lg border text-[13px] font-medium transition-colors",
        folded ? "justify-center" : "px-2.5",
        open || onPage ? "border-orange/40 bg-orange-soft text-orange" : "border-line bg-surface text-ink hover:border-line-strong hover:bg-surface-2",
      )}
    >
      {folded && working ? <Spinner className="h-3.5 w-3.5" /> : <MessageSquare className="h-4 w-4 shrink-0 text-orange" />}
      {folded ? null : (
        <>
          <span className="flex-1 text-left">Chat</span>
          {working ? <Spinner className="h-3.5 w-3.5" /> : <span className="mono text-[10px] text-muted">Ctrl J</span>}
        </>
      )}
    </button>
  );
  return folded ? <Tip label="Chat (Ctrl J)" side="right">{button}</Tip> : button;
}

const MAX_MENU_CATEGORIES = 7;

/** The menu. `onNavigate` is only passed in the mobile drawer, which can't be folded. */
function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const dashboard = useDashboard();
  const categories = useCategories();
  const ai = useAISettings();
  const navFolded = useUI((s) => s.navFolded);
  const setNavFolded = useUI((s) => s.setNavFolded);
  const inDrawer = !!onNavigate;
  const folded = navFolded && !inDrawer;
  // The dashboard query already returns the task counts, so the menu needs no extra request.
  const counts = dashboard.data?.counts;

  // Sub-pages also mark their parent as active, e.g. /categories/work for /categories.
  const isActive = (href: string) => (href === "/dashboard" ? pathname === href : pathname === href || pathname.startsWith(`${href}/`));

  const tasks: NavItem[] = [
    { href: "/dashboard", label: "Today's Runway", icon: Sun },
    { href: "/inbox", label: "Inbox", icon: Inbox, badge: counts?.inbox },
    { href: "/today", label: "Today", icon: Clock, badge: counts?.due_today },
    { href: "/upcoming", label: "Upcoming", icon: CalendarClock, badge: counts?.upcoming },
    { href: "/high-priority", label: "High Priority", icon: Flame, badge: counts?.high_priority, tone: "orange" },
    { href: "/all", label: "All Tasks", icon: ListTodo },
    { href: "/calendar", label: "Calendar", icon: CalendarDays },
    { href: "/finished", label: "Finished", icon: CheckCircle2 },
    { href: "/archived", label: "Archived", icon: Archive },
    { href: "/trash", label: "Trash", icon: Trash2 },
  ];

  const jobs: NavItem[] = [
    { href: "/jobs", label: "Job Applications", icon: BriefcaseBusiness },
    { href: "/analytics", label: "Analytics", icon: BarChart3 },
  ];

  const links = (items: NavItem[]) =>
    items.map((item) => <NavLink key={item.href} item={item} active={isActive(item.href)} folded={folded} onNavigate={onNavigate} />);

  // Only the categories in use, so the menu stays short. The rest are under "All".
  const cats = (categories.data ?? []).filter((c) => c.active_count || pathname === `/categories/${c.slug}`).slice(0, MAX_MENU_CATEGORIES);
  // Model ids can look like "vendor/model"; only the last part is shown.
  const model = (ai.data?.active_model ?? ai.data?.local_model ?? "").split("/").pop();
  const settingsActive = isActive("/settings");
  const FoldIcon = folded ? PanelLeftOpen : PanelLeftClose;

  // Built once here, because the folded menu wraps it in a tooltip.
  const settings = (
    <Link
      href="/settings"
      onClick={onNavigate}
      aria-current={settingsActive ? "page" : undefined}
      aria-label={folded ? "Settings" : undefined}
      className={cn(
        "group flex h-9 items-center gap-2.5 rounded-lg text-[13px] font-medium transition-colors",
        folded ? "justify-center" : "px-2.5",
        settingsActive ? "bg-ink text-paper" : "text-ink-2 hover:bg-surface-2 hover:text-ink",
      )}
    >
      <Settings className={cn("h-4 w-4 shrink-0", settingsActive ? "text-paper" : "text-muted")} />
      {folded ? null : (
        <>
          <span>Settings</span>
          <span className="mono ml-auto min-w-0 truncate text-[10px] font-normal opacity-70" title={model ? `AI model: ${model}` : undefined}>
            {model}
          </span>
        </>
      )}
    </Link>
  );

  return (
    <div className="flex h-full flex-col">
      {/* Logo and fold button */}
      <div className={cn("flex items-center gap-2.5 py-3", folded ? "flex-col px-2" : "px-3")}>
        <Link href="/dashboard" onClick={onNavigate} aria-label="TaskPilot AI, go to Today's Runway" className="flex min-w-0 items-center gap-2.5">
          <BrandMark />
          {folded ? null : <span className="truncate font-display text-[17px] font-semibold tracking-tight text-ink">TaskPilot AI</span>}
        </Link>
        {inDrawer ? null : (
          <Tip label={folded ? "Expand menu ( [ )" : "Collapse menu ( [ )"} side="right">
            <button
              type="button"
              aria-label={folded ? "Expand menu" : "Collapse menu"}
              onClick={() => setNavFolded(!folded)}
              className={cn("flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-2 hover:text-ink", !folded && "ml-auto")}
            >
              <FoldIcon className="h-4 w-4" />
            </button>
          </Tip>
        )}
      </div>

      {/* Chat button and link groups */}
      <nav className={cn("flex-1 overflow-y-auto pb-3", folded ? "px-2" : "px-3")} aria-label="Main navigation">
        <ChatNavButton folded={folded} onNavigate={onNavigate} />
        <NavGroup id="tasks" label="Tasks" folded={folded}>{links(tasks)}</NavGroup>
        <NavGroup id="jobs" label="Jobs" folded={folded}>{links(jobs)}</NavGroup>
        <NavGroup
          id="categories"
          label="Categories"
          folded={folded}
          action={
            <Link href="/categories" onClick={onNavigate} aria-label="All categories" className="text-[11px] font-medium text-muted hover:text-orange">
              All
            </Link>
          }
        >
          {/* Folded: one icon for all categories. Open: a coloured link for each category in use. */}
          {folded
            ? links([{ href: "/categories", label: "Categories", icon: FolderKanban }])
            : cats.map((c) => {
                const href = `/categories/${c.slug}`;
                const active = pathname === href;
                return (
                  <Link
                    key={c.id}
                    href={href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex h-[28px] items-center gap-2.5 rounded-lg px-2.5 text-[12.5px] transition-colors",
                      active ? "bg-surface-2 font-medium text-ink" : "text-ink-2 hover:bg-surface-2/70 hover:text-ink",
                    )}
                  >
                    <span className="mx-1 h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: c.color }} />
                    <span className="flex-1 truncate">{c.name}</span>
                    {c.active_count ? <span className="mono text-[10.5px] text-muted">{c.active_count}</span> : null}
                  </Link>
                );
              })}
        </NavGroup>
      </nav>

      {/* Settings stays at the bottom, below the scrolling links */}
      <div className={cn("border-t border-line py-2", folded ? "px-2" : "px-3")}>
        {folded ? <Tip label="Settings" side="right">{settings}</Tip> : settings}
      </div>
    </div>
  );
}

/** Shown while the first /auth/me request is running. */
function FullScreenLoader() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-paper">
      <BrandMark className="h-11 w-11 animate-pulse" />
      <div className="flex items-center gap-2 text-sm text-muted">
        <Spinner /> Preparing your runway…
      </div>
    </div>
  );
}

/** Registers the app-wide keyboard shortcuts. The list shown to the user is SHORTCUTS in lib/constants; keep both in step. */
function useGlobalShortcuts() {
  const router = useRouter();
  const ui = useUI;

  React.useEffect(() => {
    // Time of the last "g" press, or 0. "g" and then a letter jumps to a page.
    let pendingG = 0;
    const goMap: Record<string, string> = {
      d: "/dashboard",
      i: "/inbox",
      t: "/today",
      u: "/upcoming",
      h: "/high-priority",
      a: "/all",
      c: "/calendar",
      k: "/categories",
      j: "/jobs",
      s: "/assistant",
      n: "/analytics",
      f: "/finished",
    };

    // Single-letter shortcuts must not fire while the user types in a field.
    function isTyping(target: EventTarget | null): boolean {
      const el = target as HTMLElement | null;
      if (!el) return false;
      const tag = el.tagName?.toLowerCase();
      return tag === "input" || tag === "textarea" || tag === "select" || el.isContentEditable === true;
    }

    function onKeyDown(e: KeyboardEvent) {
      // Read the store at key time, so the listener is added once and never sees old state.
      const state = useUI.getState();
      const meta = e.metaKey || e.ctrlKey;

      // Command palette: Ctrl/Cmd + K
      if (meta && e.key.toLowerCase() === "k") {
        e.preventDefault();
        state.setCommandOpen(!state.commandOpen);
        return;
      }

      // Chat panel: Ctrl/Cmd + J
      if (meta && e.key.toLowerCase() === "j") {
        e.preventDefault();
        toggleChat();
        return;
      }

      // The two Ctrl/Cmd shortcuts above also work inside text fields. Everything below does not.
      if (isTyping(e.target)) return;

      const key = e.key.toLowerCase();
      if (e.key === "Escape") {
        state.setSidebarOpen(false);
        return;
      }
      if (meta || e.altKey) return;

      // The second key of a "g" sequence must come within 900 ms. This runs before the single keys, so "g n" opens Analytics, not New task.
      const now = Date.now();
      if (pendingG && now - pendingG < 900) {
        pendingG = 0;
        if (goMap[key]) {
          e.preventDefault();
          router.push(goMap[key]);
          return;
        }
      }

      if (key === "g") {
        pendingG = now;
        return;
      }
      if (key === "[") {
        e.preventDefault();
        state.setNavFolded(!state.navFolded);
        return;
      }
      if (key === "n") {
        e.preventDefault();
        state.setQuickAddOpen(true, "task");
        return;
      }
      if (key === "c") {
        e.preventDefault();
        state.setQuickAddOpen(true, "capture");
        return;
      }
      if (key === "?") {
        e.preventDefault();
        state.setShortcutsOpen(true);
        return;
      }
      // "/" goes to the search box of the current page. Pages without one open the command palette.
      if (key === "/") {
        const pageSearch = document.querySelector<HTMLInputElement>("[data-page-search]");
        if (pageSearch) {
          e.preventDefault();
          pageSearch.focus();
          pageSearch.select();
        } else {
          e.preventDefault();
          state.setCommandOpen(true);
        }
        return;
      }
      if (key === ",") {
        e.preventDefault();
        router.push("/settings");
        return;
      }
      if (key === "e" && !state.selectedTaskId) {
        // reserved
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [router]);
}

/** Page frame plus session guard. Nothing of the page is rendered until the user is known. */
export function AppShell({ children }: { children: React.ReactNode }) {
  const me = useMe();
  const router = useRouter();
  const qc = useQueryClient();
  const pathname = usePathname();
  const sidebarOpen = useUI((s) => s.sidebarOpen);
  const setSidebarOpen = useUI((s) => s.setSidebarOpen);
  const setQuickAddOpen = useUI((s) => s.setQuickAddOpen);
  const { resolvedTheme, setTheme } = useTheme();
  // The full chat page hides the docked panel, so no space is kept for it there.
  const chatOpen = useChatStore((s) => s.open) && pathname !== "/assistant";
  // The theme is only known in the browser. Until mounted, use the light icon so server and client HTML match.
  const [mounted, setMounted] = React.useState(false);
  const navFolded = useUI((s) => s.navFolded);
  React.useEffect(() => {
    setMounted(true);
    // The saved menu state is in localStorage, so it is loaded after the first render.
    useUI.getState().loadNav();
  }, []);
  useGlobalShortcuts();

  const unauthorised = me.isError && me.error instanceof ApiError && me.error.status === 401;

  React.useEffect(() => {
    if (unauthorised) {
      // Drop the previous user's data, but keep the ["me"] query: this component is still
      // observing it, so removing it would recreate and refetch it in an endless 401 loop.
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
      useChatStore.getState().reset();
      // Remember the page, so login can bring the user back to it.
      const next = pathname && pathname !== "/login" ? `?next=${encodeURIComponent(pathname)}` : "";
      router.replace(`/login${next}`);
    }
  }, [unauthorised, pathname, router, qc]);

  // Close the mobile drawer whenever the route changes.
  React.useEffect(() => {
    setSidebarOpen(false);
  }, [pathname, setSidebarOpen]);

  // Global fallback: if any other query reports 401 mid-session, re-check the session.
  // A 401 from ["me"] itself is handled by the redirect effect above.
  React.useEffect(() => {
    return qc.getQueryCache().subscribe((event) => {
      if (event.type !== "updated" || event.action.type !== "error" || event.query.queryKey[0] === "me") return;
      const err = event.action.error as unknown;
      if (err instanceof ApiError && err.status === 401) {
        void qc.refetchQueries({ queryKey: ["me"] }, { cancelRefetch: false });
      }
    });
  }, [qc]);

  /** Signs out. Local data is cleared even if the request fails, so the next user never sees it. */
  async function logout() {
    await api.post("/auth/logout").catch(() => undefined);
    qc.clear();
    useChatStore.getState().reset();
    toast.success("Signed out. See you on the next runway.");
    router.replace("/login");
  }

  if (me.isLoading) return <FullScreenLoader />;

  // 401 means "not signed in" and is redirected above. Any other error means the server can't be reached or failed.
  if (me.isError) {
    if (unauthorised) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-paper text-sm text-muted">
          <Spinner className="mr-2" /> Redirecting to sign in…
        </div>
      );
    }
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper p-6">
        <div className="card max-w-md p-6 text-center">
          <BrandMark className="mx-auto mb-3" />
          <h1 className="font-display text-2xl">We can&apos;t reach TaskPilot</h1>
          <p className="mt-2 text-sm text-muted">
            {me.error instanceof Error ? me.error.message : "The server did not respond."} Make sure the backend is running, then try again.
          </p>
          <Button variant="signal" className="mt-4" onClick={() => me.refetch()}>
            Try again
          </Button>
        </div>
      </div>
    );
  }

  const user = me.data!;
  const isDark = mounted && resolvedTheme === "dark";

  return (
    <div className={cn("relative z-10 min-h-screen lg:grid lg:grid-cols-[var(--nav-w)_minmax(0,1fr)]", chatOpen && "xl:pr-[400px]")}>
      {/* Desktop sidebar */}
      <aside data-nav-folded={navFolded ? "" : undefined} className="sticky top-0 hidden h-screen border-r border-line bg-paper-2/70 backdrop-blur lg:block">
        <SidebarContent />
      </aside>

      {/* Mobile drawer */}
      {sidebarOpen ? (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
          <div className="overlay !z-40" onClick={() => setSidebarOpen(false)} />
          <aside className="absolute inset-y-0 left-0 z-50 w-[280px] border-r border-line-strong bg-paper-2 shadow-[var(--shadow-pop)] animate-slide-in-right" style={{ animationName: "fade-in" }}>
            <button
              type="button"
              aria-label="Close navigation"
              onClick={() => setSidebarOpen(false)}
              className="absolute right-3 top-3 z-10 flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-surface-2 hover:text-ink"
            >
              <X className="h-4 w-4" />
            </button>
            <SidebarContent onNavigate={() => setSidebarOpen(false)} />
          </aside>
        </div>
      ) : null}

      {/* Page column: top bar, page and footer */}
      <div className="flex min-h-screen min-w-0 flex-col">
        {/* Top bar */}
        <header className="sticky top-0 z-30 border-b border-line bg-paper/85 backdrop-blur-md">
          <div className="flex h-14 items-center gap-2 px-3 sm:px-5 lg:px-8">
            <button
              type="button"
              aria-label="Open navigation"
              onClick={() => setSidebarOpen(true)}
              className="flex h-9 w-9 items-center justify-center rounded-full border border-line bg-surface text-ink-2 hover:bg-surface-2 lg:hidden"
            >
              <MenuIcon className="h-4 w-4" />
            </button>

            <button
              type="button"
              onClick={() => useUI.getState().setCommandOpen(true)}
              className="group flex h-9 min-w-0 flex-1 items-center gap-2 rounded-full border border-line bg-surface px-3.5 text-[13px] text-muted transition-colors hover:border-line-strong hover:text-ink-2 sm:max-w-[420px]"
            >
              <Search className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">Search tasks, jump to a page, or ask the copilot…</span>
              <span className="mono ml-auto hidden shrink-0 rounded border border-line bg-surface-2 px-1.5 text-[10px] sm:inline">Ctrl K</span>
            </button>

            {/* Top bar buttons */}
            <div className="ml-auto flex items-center gap-1.5 sm:gap-2">
              <Button variant="signal" size="sm" className="hidden sm:inline-flex" onClick={() => setQuickAddOpen(true, "capture")}>
                <Wand2 className="h-3.5 w-3.5" /> Quick capture
              </Button>
              <Tip label="New task (N)">
                <Button variant="outline" size="icon" className="sm:hidden" aria-label="Quick capture" onClick={() => setQuickAddOpen(true, "capture")}>
                  <Plus className="h-4 w-4" />
                </Button>
              </Tip>

              <Tip label="Chat (Ctrl J)">
                <button
                  type="button"
                  aria-label="Chat"
                  aria-pressed={chatOpen}
                  onClick={toggleChat}
                  className={cn(
                    "flex h-9 w-9 items-center justify-center rounded-full border transition-colors",
                    chatOpen ? "border-orange/40 bg-orange-soft text-orange" : "border-line bg-surface text-ink-2 hover:bg-surface-2 hover:text-ink",
                  )}
                >
                  <MessageSquare className="h-[17px] w-[17px]" />
                </button>
              </Tip>

              <Tip label={isDark ? "Switch to daylight mode" : "Switch to ink-black mode"}>
                <button
                  type="button"
                  aria-label="Toggle colour theme"
                  onClick={() => setTheme(isDark ? "light" : "dark")}
                  className="flex h-9 w-9 items-center justify-center rounded-full border border-line bg-surface text-ink-2 transition-colors hover:bg-surface-2 hover:text-ink"
                >
                  {isDark ? <Sun className="h-[17px] w-[17px]" /> : <Moon className="h-[17px] w-[17px]" />}
                </button>
              </Tip>

              <NotificationsBell />

              {/* Account menu */}
              <Menu
                align="end"
                trigger={
                  <button
                    type="button"
                    aria-label="Account menu"
                    className="ml-0.5 flex h-9 w-9 items-center justify-center rounded-full bg-ink text-[11.5px] font-semibold tracking-wide text-paper transition-opacity hover:opacity-90"
                  >
                    {initials(user.name) || <UserRound className="h-4 w-4" />}
                  </button>
                }
                items={[
                  { label: <span className="block"><span className="block text-[13px] font-medium">{user.name}</span><span className="block text-[11px] text-muted">{user.email}</span></span>, disabled: true },
                  { label: "Settings", icon: <Settings />, separatorBefore: true, onSelect: () => router.push("/settings") },
                  { label: "AI Assistant", icon: <Sparkles />, onSelect: () => router.push("/assistant") },
                  { label: "Follow system theme", icon: <SunMoon />, onSelect: () => setTheme("system") },
                  { label: "Sign out", icon: <LogOut />, danger: true, separatorBefore: true, onSelect: () => void logout() },
                ]}
              />
            </div>
          </div>
        </header>

        <main className="min-w-0 flex-1 px-4 pb-16 pt-5 sm:px-6 lg:px-8">{children}</main>

        <footer className="border-t border-line px-4 py-3 text-[11px] text-muted sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>TaskPilot AI · local-first task command centre · your data stays on this machine unless you enable a cloud provider.</span>
            <span className="mono text-[10.5px] uppercase tracking-[0.14em]">Runway · {new Date().getFullYear()}</span>
          </div>
        </footer>
      </div>

      {/* Docked chat, next to the page */}
      <ChatPanel />

      {/* Global overlays */}
      <QuickAdd />
      <CommandPalette />
      <ShortcutsDialog />
      <TaskSheet />
    </div>
  );
}
