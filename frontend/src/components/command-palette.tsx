"use client";

/**
 * Command palette (Ctrl/Cmd + K), mounted once by the app shell.
 * Finds tasks through the API, and runs actions, chat questions and page jumps from fixed lists.
 * cmdk matches the typed text against each item's `value`, so extra search words go there.
 */

import * as React from "react";
import { Command } from "cmdk";
import * as Dialog from "@radix-ui/react-dialog";
import { useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import {
  Archive,
  BarChart3,
  BriefcaseBusiness,
  CalendarDays,
  CircleDot,
  Clock,
  Flame,
  FolderKanban,
  Inbox,
  Keyboard,
  ListTodo,
  Moon,
  Plus,
  Settings,
  Sparkles,
  Sun,
  SunMoon,
  Wand2,
  CheckCircle2,
} from "lucide-react";
import { api } from "@/lib/api";
import { useChatActions } from "@/lib/chat";
import { useTasks } from "@/lib/hooks";
import { priorityMeta } from "@/lib/utils";
import { useUI } from "@/stores/ui";

// Pages offered under "Go to". `keywords` are extra words that also find the page.
const NAV = [
  { label: "Today's Runway", href: "/dashboard", icon: Sun, keywords: "home dashboard today overview" },
  { label: "Inbox", href: "/inbox", icon: Inbox, keywords: "unplanned no date" },
  { label: "Today", href: "/today", icon: Clock, keywords: "due today" },
  { label: "Upcoming", href: "/upcoming", icon: CalendarDays, keywords: "scheduled later" },
  { label: "High Priority", href: "/high-priority", icon: Flame, keywords: "p0 p1 urgent critical" },
  { label: "All Tasks", href: "/all", icon: ListTodo, keywords: "everything open ledger" },
  { label: "Calendar", href: "/calendar", icon: CalendarDays, keywords: "month schedule" },
  { label: "Categories", href: "/categories", icon: FolderKanban, keywords: "projects areas" },
  { label: "Finished", href: "/finished", icon: CheckCircle2, keywords: "completed done archive" },
  { label: "Archived", href: "/archived", icon: Archive, keywords: "set aside" },
  { label: "Job Applications", href: "/jobs", icon: BriefcaseBusiness, keywords: "jobs pipeline resume email" },
  { label: "AI Assistant", href: "/assistant", icon: Sparkles, keywords: "chat copilot plan" },
  { label: "Analytics", href: "/analytics", icon: BarChart3, keywords: "stats charts insights" },
  { label: "Settings", href: "/settings", icon: Settings, keywords: "preferences providers ai account" },
];

// Ready-made questions for the assistant. Picking one starts a new conversation.
const PROMPTS = [
  { label: "Plan my day", prompt: "Plan my day" },
  { label: "What's overdue?", prompt: "What's overdue?" },
  { label: "What should I focus on today?", prompt: "What should I focus on today?" },
  { label: "Give me an overview of my week", prompt: "Give me an overview of my week" },
  { label: "Draft a follow-up email to the recruiter", prompt: "Draft a follow-up email to the recruiter" },
];

/** The palette dialog. Open state is in stores/ui. */
export function CommandPalette() {
  const open = useUI((s) => s.commandOpen);
  const setOpen = useUI((s) => s.setCommandOpen);
  const openTask = useUI((s) => s.openTask);
  const setQuickAddOpen = useUI((s) => s.setQuickAddOpen);
  const setShortcutsOpen = useUI((s) => s.setShortcutsOpen);
  const router = useRouter();
  const { ask } = useChatActions();
  const { setTheme, resolvedTheme } = useTheme();
  // `query` is the text as typed. `search` follows it a moment later and is what goes to the server.
  const [query, setQuery] = React.useState("");
  const [search, setSearch] = React.useState("");

  // Start empty the next time it opens.
  React.useEffect(() => {
    if (!open) {
      setQuery("");
      setSearch("");
    }
  }, [open]);

  // Wait 180 ms after the last key before searching.
  React.useEffect(() => {
    const t = window.setTimeout(() => setSearch(query.trim()), 180);
    return () => window.clearTimeout(t);
  }, [query]);

  // From 2 characters on, and only while open, so the closed palette sends no requests.
  const taskSearch = useTasks({ view: "all", search: search || undefined, limit: 8 }, open && search.length >= 2);
  const tasks = search.length >= 2 ? taskSearch.data?.items ?? [] : [];

  /** Closes the palette, then runs the action. */
  const run = React.useCallback(
    (fn: () => void) => {
      setOpen(false);
      // let the dialog release focus before navigating/opening another layer
      window.setTimeout(fn, 10);
    },
    [setOpen],
  );

  const go = (href: string) => run(() => router.push(href));

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className="palette-content" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">Command palette</Dialog.Title>
          <Command shouldFilter={true} loop={true} className="flex flex-col">
            <div className="flex items-center gap-2 border-b border-line px-4">
              <Command.Input
                autoFocus
                value={query}
                onValueChange={setQuery}
                placeholder="Search tasks, jump to a page, or ask the copilot…"
                className="h-12 flex-1 bg-transparent text-[15px] text-ink outline-none placeholder:text-muted"
              />
              <kbd className="mono rounded border border-line bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted">ESC</kbd>
            </div>
            <Command.List className="max-h-[min(62vh,460px)] overflow-y-auto p-2">
              <Command.Empty className="px-3 py-8 text-center text-sm text-muted">
                No matches{search ? ` for “${search}”` : ""}. Try a task title or a page name.
              </Command.Empty>

              {/* Matching tasks */}
              {search.length >= 2 ? (
                <Command.Group heading="Tasks" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:font-mono [&_[cmdk-group-heading]]:text-[10px] [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-[0.14em] [&_[cmdk-group-heading]]:text-muted">
                  {tasks.map((t) => {
                    const meta = priorityMeta(t.priority);
                    return (
                      <Command.Item
                        key={t.id}
                        value={`task ${t.title}`}
                        onSelect={() => run(() => openTask(t.id))}
                        className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm text-ink data-[selected=true]:bg-surface-2"
                      >
                        <CircleDot className={`h-3.5 w-3.5 shrink-0 ${meta.color}`} />
                        <span className="flex-1 truncate">{t.title}</span>
                        <span className={`mono text-[10.5px] ${meta.color}`}>{meta.code}</span>
                        {t.category ? <span className="hidden text-[11px] text-muted sm:inline">{t.category.name}</span> : null}
                      </Command.Item>
                    );
                  })}
                  {!taskSearch.isLoading && tasks.length === 0 ? (
                    <div className="px-2.5 py-2 text-[12.5px] text-muted">No tasks match “{search}”.</div>
                  ) : null}
                </Command.Group>
              ) : null}

              {/* Actions */}
              <Command.Group heading="Actions" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:font-mono [&_[cmdk-group-heading]]:text-[10px] [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-[0.14em] [&_[cmdk-group-heading]]:text-muted">
                <PaletteItem icon={<Plus />} onSelect={() => run(() => setQuickAddOpen(true))} value="new task create add">
                  New task <span className="ml-auto mono text-[10px] text-muted">N</span>
                </PaletteItem>
                <PaletteItem icon={<Wand2 />} onSelect={() => run(() => setQuickAddOpen(true))} value="quick capture natural language ai">
                  Quick capture in natural language <span className="ml-auto mono text-[10px] text-muted">C</span>
                </PaletteItem>
                <PaletteItem
                  icon={resolvedTheme === "dark" ? <Sun /> : <Moon />}
                  onSelect={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
                  value="toggle theme dark light mode"
                >
                  Switch to {resolvedTheme === "dark" ? "daylight" : "ink-black"} mode
                </PaletteItem>
                <PaletteItem
                  icon={<SunMoon />}
                  onSelect={() => setTheme("system")}
                  value="system theme auto"
                >
                  Follow system theme
                </PaletteItem>
                <PaletteItem icon={<Keyboard />} onSelect={() => run(() => setShortcutsOpen(true))} value="keyboard shortcuts keys help">
                  Keyboard shortcuts <span className="ml-auto mono text-[10px] text-muted">?</span>
                </PaletteItem>
              </Command.Group>

              {/* Questions for the assistant */}
              <Command.Group heading="Ask the copilot" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:font-mono [&_[cmdk-group-heading]]:text-[10px] [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-[0.14em] [&_[cmdk-group-heading]]:text-muted">
                {PROMPTS.map((p) => (
                  <PaletteItem
                    key={p.prompt}
                    icon={<Sparkles />}
                    value={`ai ${p.label} ${p.prompt}`}
                    onSelect={() => run(() => ask(p.prompt))}
                  >
                    {p.label}
                  </PaletteItem>
                ))}
              </Command.Group>

              {/* Pages */}
              <Command.Group heading="Go to" className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:font-mono [&_[cmdk-group-heading]]:text-[10px] [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-[0.14em] [&_[cmdk-group-heading]]:text-muted">
                {NAV.map((n) => {
                  const Icon = n.icon;
                  return (
                    <PaletteItem key={n.href} icon={<Icon />} value={`go ${n.label} ${n.keywords}`} onSelect={() => go(n.href)}>
                      {n.label}
                    </PaletteItem>
                  );
                })}
              </Command.Group>
            </Command.List>
            {/* Key hints */}
            <div className="flex items-center justify-between border-t border-line px-4 py-2 text-[11px] text-muted">
              <span>
                <kbd className="mono rounded border border-line bg-surface-2 px-1">↑↓</kbd> browse ·{" "}
                <kbd className="mono rounded border border-line bg-surface-2 px-1">↵</kbd> open
              </span>
              <span className="mono text-[10.5px]">TaskPilot Command</span>
            </div>
          </Command>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** One row with an icon. `value` is the text that the search matches. */
function PaletteItem({
  icon,
  children,
  value,
  onSelect,
}: {
  icon: React.ReactNode;
  children: React.ReactNode;
  value: string;
  onSelect: () => void;
}) {
  return (
    <Command.Item
      value={value}
      onSelect={onSelect}
      className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13.5px] text-ink data-[selected=true]:bg-surface-2 [&_svg]:h-4 [&_svg]:w-4 [&_svg]:text-muted"
    >
      {icon}
      <span className="flex flex-1 items-center gap-2">{children}</span>
    </Command.Item>
  );
}
