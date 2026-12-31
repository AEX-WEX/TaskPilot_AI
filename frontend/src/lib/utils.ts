import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import {
  format,
  formatDistanceToNowStrict,
  isToday,
  isTomorrow,
  isYesterday,
  isThisYear,
  parseISO,
  differenceInCalendarDays,
  startOfDay,
  isValid,
} from "date-fns";
import type { Task } from "./types";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function parseDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  try {
    const d = parseISO(value);
    return isValid(d) ? d : null;
  } catch {
    return null;
  }
}

/** Human, timezone-aware due label. */
export function formatDue(value: string | null | undefined, options: { withTime?: boolean; compact?: boolean } = {}): string {
  const d = parseDate(value);
  if (!d) return "No date";
  const withTime = options.withTime ?? true;
  const time = withTime ? `, ${format(d, "HH:mm")}` : "";
  if (isToday(d)) return `Today${time}`;
  if (isTomorrow(d)) return `Tomorrow${time}`;
  if (isYesterday(d)) return `Yesterday${time}`;
  const days = differenceInCalendarDays(d, startOfDay(new Date()));
  if (days > 1 && days < 7) return `${format(d, "EEE")}${time}`;
  if (isThisYear(d)) return `${format(d, "d MMM")}${options.compact ? "" : time}`;
  return `${format(d, "d MMM yyyy")}${options.compact ? "" : time}`;
}

export function formatDueShort(value: string | null | undefined): string {
  const d = parseDate(value);
  if (!d) return "—";
  return format(d, "d MMM, HH:mm");
}

export function relativeTime(value: string | null | undefined): string {
  const d = parseDate(value);
  if (!d) return "";
  const diff = Date.now() - d.getTime();
  if (Math.abs(diff) < 60_000) return "just now";
  return formatDistanceToNowStrict(d, { addSuffix: true });
}

export function toDateTimeLocal(value: string | null | undefined): string {
  const d = parseDate(value);
  if (!d) return "";
  return format(d, "yyyy-MM-dd'T'HH:mm");
}

export function fromDateTimeLocal(value: string): string | null {
  if (!value) return null;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return null;
  return d.toISOString();
}

export interface PriorityMeta {
  code: string;
  label: string;
  short: string;
  color: string;
  bg: string;
  hex: string;
  description: string;
}

export const PRIORITIES: PriorityMeta[] = [
  {
    code: "P0", label: "Critical", short: "Do first", color: "text-orange",
    bg: "bg-orange-soft text-orange border-orange/30", hex: "#D9482B",
    description: "Urgent and high impact — act now.",
  },
  {
    code: "P1", label: "High", short: "High", color: "text-amber",
    bg: "bg-amber-soft text-amber border-amber/25", hex: "#A66A12",
    description: "Important — schedule soon.",
  },
  {
    code: "P2", label: "Medium", short: "Medium", color: "text-pine",
    bg: "bg-pine-soft text-pine border-pine/25", hex: "#1F4D3F",
    description: "Normal priority — plan it in.",
  },
  {
    code: "P3", label: "Low", short: "Later", color: "text-muted",
    bg: "bg-surface-2 text-muted border-line-strong", hex: "#7C7569",
    description: "Nice to do when there's room.",
  },
];

export function priorityMeta(priority: number): PriorityMeta {
  return PRIORITIES[Math.max(0, Math.min(3, priority))] ?? PRIORITIES[2];
}

export function formatMinutes(total: number | null | undefined): string {
  if (!total) return "0m";
  if (total < 60) return `${total}m`;
  const h = Math.floor(total / 60);
  const m = total % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("");
}

export function greetingFor(name: string, now = new Date()): string {
  const h = now.getHours();
  const part = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  const first = (name || "").split(" ")[0] || "there";
  return `${part}, ${first}`;
}

export function taskSearchText(task: Task): string {
  return [
    task.title,
    task.description ?? "",
    task.category?.name ?? "",
    ...task.tags.map((t) => t.name),
  ]
    .join(" ")
    .toLowerCase();
}

export function humanizeAction(action: string): string {
  return action.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export const FREQ_LABELS: Record<string, string> = {
  daily: "Every day",
  weekdays: "Every weekday",
  weekly: "Every week",
  monthly: "Every month",
  yearly: "Every year",
};

/** "https://www.example.com/apply" → "example.com", for showing where a link goes. */
export function linkHost(link: string): string {
  try {
    return new URL(link).hostname.replace(/^www\./, "");
  } catch {
    return link;
  }
}

/** Toast after completing a task; repeating ones mention the streak. */
export function doneMessage(task: Pick<Task, "streak">): string {
  const n = task.streak?.current ?? 0;
  if (!n) return "Task completed.";
  return n === 1 ? "Done. Your streak starts at 1." : `Done. ${n} in a row${n === task.streak?.best ? ", your best yet" : ""}.`;
}

export const STATUS_LABELS: Record<string, string> = {
  active: "Open",
  completed: "Finished",
  archived: "Archived",
};

export function formatClock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}
