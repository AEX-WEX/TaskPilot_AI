"use client";

/**
 * Side sheet to view and edit one task. Mounted once by the app shell; opens when stores/ui has a selectedTaskId.
 * There is no Save button. Title, description and notes save themselves shortly after typing stops; the other fields
 * save when they change or lose focus. Almost every change goes through useTaskAction, which refreshes all task data.
 * The user always decides: a manual priority wins over the engine, and a suggested deadline is only set after "Accept".
 */

import * as React from "react";
import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  Archive,
  ArchiveRestore,
  BellRing,
  Brain,
  CalendarClock,
  Check,
  CheckCircle2,
  ChevronRight,
  Circle,
  Clock,
  Copy,
  ExternalLink,
  FileText,
  Flame,
  History,
  Layers,
  Link2,
  MoreHorizontal,
  Paperclip,
  Play,
  Plus,
  Repeat,
  RotateCcw,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api, attachmentUrl, errorMessage } from "@/lib/api";
import { useCategories, useRefreshTasks, useTask, useTaskAction } from "@/lib/hooks";
import type { PriorityFactor, Task } from "@/lib/types";
import {
  cn,
  doneMessage,
  formatBytes,
  formatDue,
  formatDueShort,
  FREQ_LABELS,
  fromDateTimeLocal,
  humanizeAction,
  priorityMeta,
  PRIORITIES,
  relativeTime,
  toDateTimeLocal,
} from "@/lib/utils";
import { Badge, Button, Input, Label, PriorityTicks, Select, Skeleton, Textarea } from "@/components/ui";
import { useTrashedToast } from "@/lib/trash";
import { Menu, Sheet, Tip } from "@/components/ui/overlays";
import { useUI } from "@/stores/ui";

/** Date for the quick due-date buttons, in the user's local time. After 18:00, "this evening" means tomorrow evening. */
function duePreset(kind: "evening" | "tomorrow" | "nextweek"): Date {
  const d = new Date();
  if (kind === "evening") {
    d.setHours(18, 0, 0, 0);
    if (d.getTime() <= Date.now()) d.setDate(d.getDate() + 1);
  } else if (kind === "tomorrow") {
    d.setDate(d.getDate() + 1);
    d.setHours(9, 0, 0, 0);
  } else {
    d.setDate(d.getDate() + 7);
    d.setHours(9, 0, 0, 0);
  }
  return d;
}

/** Small heading of a section, with an optional icon and something on the right. */
function SectionLabel({ icon, children, right }: { icon?: React.ReactNode; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div className="mb-2 flex items-center justify-between gap-2">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">
        {icon ? <span className="[&_svg]:h-3.5 [&_svg]:w-3.5">{icon}</span> : null}
        {children}
      </div>
      {right}
    </div>
  );
}

/**
 * One line of "Why this priority?": what counted, and how many points it added or removed.
 * Field names can differ (label or name, points or delta), so both are accepted.
 */
function FactorRow({ f, index }: { f: PriorityFactor; index: number }) {
  const label = String(f.label ?? f.name ?? `Factor ${index + 1}`);
  const detail = f.detail ? String(f.detail) : "";
  const points = typeof f.points === "number" ? f.points : typeof f.delta === "number" ? (f.delta as number) : null;
  return (
    <li className="flex items-start justify-between gap-3 py-1 text-[12.5px]">
      <span className="min-w-0">
        <span className="font-medium text-ink-2">{label}</span>
        {detail ? <span className="text-muted"> — {detail}</span> : null}
      </span>
      {points !== null ? (
        <span className={cn("mono shrink-0 text-[11.5px]", points >= 0 ? "text-ink-2" : "text-muted")}>
          {points > 0 ? "+" : ""}
          {Math.round(points * 100) / 100}
        </span>
      ) : null}
    </li>
  );
}

/** The sheet's content. Mounted with key={taskId}, so another task always starts with fresh state. */
function TaskSheetInner({ taskId }: { taskId: string }) {
  const closeTask = useUI((s) => s.closeTask);
  const openTask = useUI((s) => s.openTask);
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  const taskQuery = useTask(taskId);
  const task = taskQuery.data;
  const categories = useCategories();

  // ---- Autosaved text fields -------------------------------------------------
  const [title, setTitle] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [notes, setNotes] = React.useState("");
  const [link, setLink] = React.useState("");
  const [dirty, setDirty] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [savedAt, setSavedAt] = React.useState<Date | null>(null);
  // Id of the task that was copied into the fields. See the effect below.
  const loadedId = React.useRef<string | null>(null);
  // Refs with the latest values, for saves that run later (timer, closing the sheet) and would otherwise see old ones.
  const taskRef = React.useRef<Task | undefined>(undefined);
  taskRef.current = task;
  const formRef = React.useRef({ title, description, notes });
  formRef.current = { title, description, notes };
  const dirtyRef = React.useRef(false);
  dirtyRef.current = dirty;

  // Copy the task into the fields only once. Later refetches must not overwrite what the user is typing.
  React.useEffect(() => {
    if (task && loadedId.current !== task.id) {
      loadedId.current = task.id;
      setTitle(task.title);
      setDescription(task.description ?? "");
      setNotes(task.notes ?? "");
      setLink(task.link ?? "");
      setDirty(false);
      setSaving(false);
      setSavedAt(null);
      setTagsText(task.tags.map((t) => t.name).join(", "));
      setEstimate(task.estimate_minutes ? String(task.estimate_minutes) : "");
      setNewSubtask("");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task?.id]);

  /** Saves the title, description and notes, but only the ones that changed. An empty title is never sent. */
  const saveNow = React.useCallback(async () => {
    const current = taskRef.current;
    if (!current) return;
    const f = formRef.current;
    const payload: Record<string, unknown> = {};
    const trimmed = f.title.trim();
    if (trimmed && trimmed !== current.title) payload.title = trimmed;
    if ((f.description || "") !== (current.description || "")) payload.description = f.description || null;
    if ((f.notes || "") !== (current.notes || "")) payload.notes = f.notes || null;
    if (Object.keys(payload).length === 0) {
      setDirty(false);
      return;
    }
    setSaving(true);
    try {
      const updated = await api.patch<Task>(`/tasks/${current.id}`, payload);
      qc.setQueryData(["task", current.id], updated);
      setSavedAt(new Date());
      setDirty(false);
      refresh();
    } catch (err) {
      toast.error(`Couldn't save: ${errorMessage(err)}`);
    } finally {
      setSaving(false);
    }
  }, [qc, refresh]);

  // Autosave: 800 ms after the last key.
  React.useEffect(() => {
    if (!dirty || !task) return;
    const t = window.setTimeout(() => {
      void saveNow();
    }, 800);
    return () => window.clearTimeout(t);
  }, [title, description, notes, dirty, task, saveNow]);

  // Flush pending edits when the sheet closes.
  // The ref is needed because the state in this closure can be old. The cleanup also runs each time saveNow
  // changes, which is on every render because `refresh` is a new function each time.
  React.useEffect(() => {
    return () => {
      if (dirtyRef.current) void saveNow();
    };
  }, [saveNow]);

  // ---- Task mutations ----------------------------------------------------------
  const trashed = useTrashedToast();
  const complete = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/complete`), { success: doneMessage });
  const restore = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/restore`), { success: "Task restored." });
  const archive = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/archive`), { success: "Task archived." });
  const unarchive = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/unarchive`), { success: "Task moved back to open." });
  const duplicate = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/duplicate`), {
    success: () => "Task duplicated.",
  });
  // Delete moves the task to the trash. The toast with "Undo" replaces the normal success message, so return null.
  const remove = useTaskAction(() => api.del(`/tasks/${taskId}`), {
    success: () => {
      trashed("Task moved to Trash.", { task_ids: [taskId] });
      closeTask();
      return null;
    },
  });
  // A manual priority stays until the user gives it back with resetPriority.
  const overridePriority = useTaskAction((priority: number) => api.post<Task>(`/tasks/${taskId}/priority-override`, { priority }), {
    success: (t) => `Priority set to ${t.priority_code} · ${t.priority_label}. You're in control — this won't be changed automatically.`,
  });
  const resetPriority = useTaskAction(() => api.del<Task>(`/tasks/${taskId}/priority-override`), {
    success: (t) => `Priority returned to the engine: ${t.priority_code} · ${t.priority_label}.`,
  });
  const acceptDue = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/suggested-due/accept`), { success: "Suggested deadline applied." });
  const dismissDue = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/suggested-due/dismiss`), { success: "Suggestion dismissed." });
  const patch = useTaskAction((body: Record<string, unknown>) => api.patch<Task>(`/tasks/${taskId}`, body), {});
  // The AI replaces a long pasted description with a short summary, and may find a link. The original stays under "Context".
  const summarize = useTaskAction(() => api.post<Task>(`/tasks/${taskId}/summarize`), {
    success: (t) => {
      qc.setQueryData(["task", taskId], t);
      // Fill the fields by hand, because the copy effect above runs only once per task.
      setDescription(t.description ?? "");
      setLink(t.link ?? "");
      return "Summary written. The original text is under Context.";
    },
  });
  const addSubtask = useTaskAction((title: string) => api.post<Task>(`/tasks/${taskId}/subtasks`, { title }), { success: "Subtask added." });
  const uploadAttachment = useTaskAction((file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return api.upload(`/tasks/${taskId}/attachments`, fd);
  }, { success: "Attachment uploaded." });
  const removeAttachment = useTaskAction((attId: string) => api.del(`/tasks/attachments/${attId}`), { success: "Attachment removed." });
  // Sends the full list of prerequisites; the server replaces the old list with it.
  const setDependencies = useTaskAction((ids: string[]) => api.put<Task>(`/tasks/${taskId}/dependencies`, { depends_on: ids }), {});
  const subtaskAction = useTaskAction(
    ({ id, action }: { id: string; action: "complete" | "restore" | "delete" }) =>
      action === "delete" ? api.del(`/tasks/${id}`) : api.post(`/tasks/${id}/${action}`),
    {},
  );

  // Local UI state
  // Text in the fields that save on leaving them, and state of the prerequisite list.
  const [tagsText, setTagsText] = React.useState("");
  const [estimate, setEstimate] = React.useState("");
  const [newSubtask, setNewSubtask] = React.useState("");
  const [depToAdd, setDepToAdd] = React.useState("");
  const [candidateDeps, setCandidateDeps] = React.useState<Task[]>([]);
  const [loadingDeps, setLoadingDeps] = React.useState(false);
  const fileRef = React.useRef<HTMLInputElement>(null);

  /** Loads the tasks for the "Add a prerequisite" list when it is first used. An error just leaves the list empty. */
  async function loadCandidateDeps() {
    if (candidateDeps.length || loadingDeps) return;
    setLoadingDeps(true);
    try {
      const res = await api.get<{ items: Task[] }>("/tasks?view=all&limit=200&sort=title");
      setCandidateDeps(res.items);
    } catch {
      /* ignore */
    } finally {
      setLoadingDeps(false);
    }
  }

  // Loading and error states. The close button must work in both.
  if (taskQuery.isLoading || !task) {
    if (taskQuery.isError) {
      return (
        <>
          <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
            <div className="eyebrow">Task</div>
            <button type="button" aria-label="Close task details" onClick={closeTask} className="rounded-full p-1.5 text-muted hover:bg-surface-2 hover:text-ink">
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="p-6 text-sm text-danger">{errorMessage(taskQuery.error)}</div>
        </>
      );
    }
    return (
      <>
        <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
          <div className="eyebrow">Loading task…</div>
          <button type="button" aria-label="Close task details" onClick={closeTask} className="rounded-full p-1.5 text-muted hover:bg-surface-2 hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="space-y-4 p-5">
          <Skeleton className="h-7 w-3/4" />
          <Skeleton className="h-20 w-full" />
          <Skeleton className="h-28 w-full" />
          <Skeleton className="h-16 w-full" />
        </div>
      </>
    );
  }

  const completed = task.status === "completed";
  const archived = task.status === "archived";
  const meta = priorityMeta(task.priority);
  const engineMeta = task.ai_suggested_priority !== null && task.ai_suggested_priority !== undefined ? priorityMeta(task.ai_suggested_priority) : null;
  const deps = task.depends_on ?? [];
  const depIds = new Set(deps.map((d) => d.id));
  // Prerequisites that can be added: not this task, not already added, and no subtasks.
  const candidates = candidateDeps.filter((c) => c.id !== task.id && !depIds.has(c.id) && !c.parent_id);

  const categoryValue = task.category?.id ?? "";
  const recurrence = task.recurrence;
  const recFreq = recurrence?.freq ?? "none";
  const original = typeof task.ai_meta?.original_text === "string" ? task.ai_meta.original_text.trim() : "";
  // A long pasted text is still the whole description, so offer to shorten it.
  const unsummarised = original.length > 280 && original === description.trim();
  // These two repeat on fixed days: a missed day moves on by itself, so they get a different hint text.
  const isDaily = recFreq === "daily" || recFreq === "weekdays";

  /** Saves the link when the field loses focus, then shows it as the server stored it. */
  function commitLink() {
    const next = link.trim();
    if (next === (task!.link ?? "")) return;
    patch.mutate({ link: next || null }, { onSuccess: (t) => setLink(t.link ?? "") });
  }

  /** Turns "#Work, home" into clean tag names (lower case, no duplicates, at most 20) and saves them if they changed. */
  function commitTags(nextText = tagsText) {
    const next = Array.from(
      new Set(
        nextText
          .split(",")
          .map((t) => t.trim().replace(/^#/, "").toLowerCase())
          .filter(Boolean),
      ),
    ).slice(0, 20);
    const current = task!.tags.map((t) => t.name).sort();
    if (JSON.stringify([...next].sort()) === JSON.stringify(current)) return;
    patch.mutate({ tags: next });
  }

  /** Saves the estimate in minutes. Empty removes it; an invalid number brings back the old value. */
  function commitEstimate() {
    const value = estimate.trim();
    const n = value ? Number(value) : null;
    if (n === null && task!.estimate_minutes === null) return;
    if (n !== null && (!Number.isFinite(n) || n < 1)) {
      toast.error("Estimate must be at least 1 minute.");
      setEstimate(task!.estimate_minutes ? String(task!.estimate_minutes) : "");
      return;
    }
    if (n === task!.estimate_minutes) return;
    patch.mutate({ estimate_minutes: n === null ? null : Math.round(n) });
  }

  return (
    <>
      {/* Header */}
      <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3">
        <div className="flex items-center gap-2">
          <PriorityTicks priority={task.priority} />
          <span className={cn("mono text-[11px] font-semibold uppercase tracking-[0.12em]", meta.color)}>
            {meta.code} · {meta.label}
          </span>
          {task.status === "completed" ? <Badge tone="pine"><CheckCircle2 className="h-3 w-3" /> Finished</Badge> : null}
          {archived ? <Badge tone="slate"><Archive className="h-3 w-3" /> Archived</Badge> : null}
        </div>
        <div className="flex items-center gap-0.5">
          <Menu
            trigger={
              <button type="button" aria-label="Task actions" className="flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-surface-2 hover:text-ink">
                <MoreHorizontal className="h-4 w-4" />
              </button>
            }
            items={[
              completed || archived
                ? { label: "Restore to open", icon: <RotateCcw />, onSelect: () => restore.mutate(undefined as never) }
                : { label: "Mark complete", icon: <Check />, onSelect: () => complete.mutate(undefined as never) },
              archived
                ? { label: "Unarchive", icon: <ArchiveRestore />, onSelect: () => unarchive.mutate(undefined as never) }
                : { label: "Archive", icon: <Archive />, onSelect: () => archive.mutate(undefined as never) },
              {
                label: "Duplicate",
                icon: <Copy />,
                onSelect: () =>
                  duplicate.mutate(undefined as never, {
                    onSuccess: (copy: Task) => openTask(copy.id),
                  }),
              },
              { label: "Delete", icon: <Trash2 />, danger: true, separatorBefore: true, onSelect: () => remove.mutate(undefined as never) },
            ]}
          />
          <button type="button" aria-label="Close task details" onClick={closeTask} className="flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-surface-2 hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto px-5 pb-8 pt-4">
        {/* Title + complete */}
        <div className="flex items-start gap-3">
          <button
            type="button"
            aria-label={completed || archived ? "Restore task" : "Complete task"}
            onClick={() => (completed || archived ? restore.mutate(undefined as never) : complete.mutate(undefined as never))}
            className={cn(
              "mt-1.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border-2 transition-all",
              completed || archived ? "border-pine bg-pine text-white" : "border-line-strong hover:border-pine hover:bg-pine-soft",
            )}
          >
            {completed || archived ? <Check className="h-3.5 w-3.5" strokeWidth={3} /> : null}
          </button>
          <textarea
            value={title}
            onChange={(e) => {
              setTitle(e.target.value.replace(/\n/g, " "));
              setDirty(true);
            }}
            onBlur={() => void saveNow()}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                (e.target as HTMLTextAreaElement).blur();
              }
            }}
            rows={Math.max(1, Math.min(3, Math.ceil(title.length / 42)))}
            maxLength={300}
            aria-label="Task title"
            className={cn(
              "w-full flex-1 resize-none bg-transparent font-display text-[24px] font-medium leading-[1.15] tracking-[-0.015em] text-ink outline-none placeholder:text-muted",
              completed && "text-muted line-through decoration-muted/50",
            )}
            placeholder="Task title"
          />
        </div>

        {/* Save state and last change */}
        <div className="mt-1.5 flex items-center justify-between pl-9 text-[11px] text-muted">
          <span>
            {saving ? "Saving…" : dirty ? "Unsaved changes…" : savedAt ? `Saved ${savedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : `Created ${formatDueShort(task.created_at)}`}
          </span>
          <span className="mono">Updated {relativeTime(task.updated_at)}</span>
        </div>

        {/* Priority */}
        <div role="group" aria-label="Priority" className="mt-4 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11px] font-medium text-muted">Priority</span>
          {PRIORITIES.map((p, i) => (
            <button
              key={p.code}
              type="button"
              aria-pressed={task.priority === i}
              disabled={overridePriority.isPending}
              onClick={() => {
                // Clicking the current priority still counts if the engine chose it: it makes that choice the user's own.
                if (task.priority === i && task.priority_override) return;
                overridePriority.mutate(i);
              }}
              title={p.description}
              className={cn(
                "mono inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-medium transition-all disabled:opacity-60",
                task.priority === i && task.priority_override
                  ? cn("ring-2 ring-orange/30", p.bg)
                  : task.priority === i
                    ? "border-line-strong bg-surface text-ink"
                    : "border-line bg-surface/60 text-muted hover:border-line-strong hover:text-ink",
              )}
            >
              {p.code}
              <span className="font-sans">{p.label}</span>
            </button>
          ))}
          {task.priority_override ? (
            <Tip label="Discard your manual override and let the engine decide again">
              <Button size="xs" variant="ghost" onClick={() => resetPriority.mutate(undefined as never)} loading={resetPriority.isPending}>
                <RotateCcw className="h-3 w-3" /> Return to engine
              </Button>
            </Tip>
          ) : null}
        </div>

        {/* Suggested deadline */}
        {task.suggested_due_at && !task.due_at && task.status === "active" ? (
          <section className="mt-3 flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-amber/30 bg-amber-soft/50 px-3.5 py-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 text-[12px] font-semibold text-amber">
                <CalendarClock className="h-3.5 w-3.5" /> Suggested deadline · AI suggestion, not applied
              </div>
              <div className="mt-0.5 text-[13px] font-medium text-ink">{formatDue(task.suggested_due_at)}</div>
              {task.suggested_due_reason ? <p className="mt-0.5 text-[12px] leading-snug text-ink-2">{task.suggested_due_reason}</p> : null}
            </div>
            <div className="flex gap-1.5">
              <Button size="xs" variant="primary" onClick={() => acceptDue.mutate(undefined as never)} loading={acceptDue.isPending}>
                Accept
              </Button>
              <Button size="xs" variant="outline" onClick={() => dismissDue.mutate(undefined as never)} loading={dismissDue.isPending}>
                Dismiss
              </Button>
            </div>
          </section>
        ) : null}

        {/* Details grid */}
        <section className="mt-4 grid grid-cols-2 gap-3">
          <div>
            <Label htmlFor="ts-category">Category</Label>
            <Select
              id="ts-category"
              value={categoryValue}
              onChange={(e) => patch.mutate({ category_id: e.target.value || null })}
            >
              {(categories.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
            <p className="mt-1 text-[11px] leading-snug text-muted">
              {task.category_override ? "Pinned by you." : task.category_source === "ai" ? "AI-classified — change it if it's off." : "Auto-classified from the text."}
            </p>
          </div>
          <div>
            <Label htmlFor="ts-due">Due date</Label>
            <div className="flex gap-1.5">
              <Input
                id="ts-due"
                type="datetime-local"
                value={toDateTimeLocal(task.due_at)}
                onChange={(e) => patch.mutate({ due_at: e.target.value ? fromDateTimeLocal(e.target.value) : null })}
              />
              {task.due_at ? (
                <Tip label="Clear due date">
                  <Button variant="outline" size="icon" aria-label="Clear due date" onClick={() => patch.mutate({ due_at: null })}>
                    <X className="h-3.5 w-3.5" />
                  </Button>
                </Tip>
              ) : null}
            </div>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {([
                { label: "This evening", kind: "evening" as const },
                { label: "Tomorrow 9am", kind: "tomorrow" as const },
                { label: "Next week", kind: "nextweek" as const },
              ]).map((p) => (
                <button
                  key={p.kind}
                  type="button"
                  onClick={() => patch.mutate({ due_at: duePreset(p.kind).toISOString() })}
                  className="rounded-full border border-line bg-surface px-2 py-0.5 text-[11px] text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          <div>
            <Label htmlFor="ts-estimate">Estimate (minutes)</Label>
            <Input
              id="ts-estimate"
              type="number"
              min={1}
              value={estimate}
              onChange={(e) => setEstimate(e.target.value)}
              onBlur={commitEstimate}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              }}
              placeholder="e.g. 45"
            />
          </div>
          <div>
            <Label htmlFor="ts-recur">Repeat</Label>
            <Select
              id="ts-recur"
              value={recFreq}
              onChange={(e) => {
                const freq = e.target.value;
                if (freq === "none") patch.mutate({ recurrence: null });
                else patch.mutate({ recurrence: { freq, interval: recurrence?.interval ?? 1, days: [] } });
              }}
            >
              <option value="none">Doesn&apos;t repeat</option>
              {Object.entries(FREQ_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
            {/* How the repeat works, and the streak */}
            {recurrence ? (
              <p className="mt-1 flex items-center gap-1 text-[11px] text-muted">
                <Repeat className="h-3 w-3 shrink-0" /> {FREQ_LABELS[recurrence.freq] ?? recurrence.freq}
                {recurrence.interval > 1 ? ` · every ${recurrence.interval}` : ""} —{" "}
                {isDaily ? "you get a reminder at the due time each day. A missed day moves on to the next." : "the next one is created when you complete this one."}
              </p>
            ) : null}
            {recurrence && task.streak ? (
              <p className="mt-1 flex items-center gap-1 text-[12px] text-ink-2">
                <Flame className={cn("h-3.5 w-3.5", task.streak.current ? "text-orange" : "text-muted")} />
                <span>
                  Streak <span className="mono font-semibold text-ink">{task.streak.current}</span> · best <span className="mono font-semibold text-ink">{task.streak.best}</span>
                </span>
              </p>
            ) : null}
          </div>
        </section>

        {/* Dependencies banner */}
        {task.blocked && deps.length > 0 ? (
          <div className="mt-4 flex items-start gap-2 rounded-xl border border-amber/30 bg-amber-soft/60 px-3 py-2.5 text-[12.5px] text-ink-2">
            <Link2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber" />
            <span>
              Blocked by <span className="font-medium text-ink">{deps.find((d) => d.status !== "completed")?.title ?? "a prerequisite"}</span>. Finish the prerequisite first — the priority engine also accounts for this.
            </span>
          </div>
        ) : null}

        {/* Link */}
        <div className="mt-3">
          <Label htmlFor="ts-link">Link</Label>
          <div className="flex gap-1.5">
            <Input
              id="ts-link"
              type="url"
              value={link}
              onChange={(e) => setLink(e.target.value)}
              onBlur={commitLink}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              }}
              maxLength={2000}
              placeholder="https://… apply page, form or document"
            />
            {task.link ? (
              <Tip label="Open link">
                <a
                  href={task.link}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="Open link"
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-line bg-surface text-ink-2 transition-colors hover:border-line-strong hover:text-orange"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              </Tip>
            ) : null}
          </div>
        </div>

        {/* Description */}
        <section className="mt-5">
          <SectionLabel
            icon={<FileText />}
            right={
              unsummarised ? (
                <Button variant="outline" size="xs" onClick={() => summarize.mutate(undefined as never)} loading={summarize.isPending}>
                  <Sparkles className="h-3 w-3" /> Summarise
                </Button>
              ) : null
            }
          >
            Description
          </SectionLabel>
          <Textarea
            value={description}
            onChange={(e) => {
              setDescription(e.target.value);
              setDirty(true);
            }}
            onBlur={() => void saveNow()}
            rows={3}
            maxLength={6000}
            placeholder="What does done look like? Add context, links or acceptance criteria."
            className="field-sizing-content max-h-80 min-h-[76px] resize-y bg-surface text-[13.5px] leading-relaxed"
          />
        </section>

        {/* Original text, shown once the description says something else */}
        {original && original !== description.trim() ? (
          <details key={task.id} className="group mt-4">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded text-[11px] font-semibold uppercase tracking-[0.12em] text-muted hover:text-ink [&::-webkit-details-marker]:hidden">
              <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" /> Context
              <span className="font-normal normal-case tracking-normal">· original text</span>
            </summary>
            <div className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-line bg-surface-2 px-3 py-2 text-[13px] leading-relaxed text-ink-2">{task.ai_meta!.original_text}</div>
          </details>
        ) : null}

        {/* Notes */}
        <section className="mt-4">
          <SectionLabel icon={<FileText />}>Notes</SectionLabel>
          <Textarea
            value={notes}
            onChange={(e) => {
              setNotes(e.target.value);
              setDirty(true);
            }}
            onBlur={() => void saveNow()}
            rows={3}
            maxLength={50000}
            placeholder="Longer notes, meeting minutes, decisions… autosaved as you type."
            className="min-h-[76px] resize-y bg-surface text-[13.5px] leading-relaxed"
          />
        </section>

        {/* Tags */}
        <section className="mt-4">
          <SectionLabel icon={<span className="mono text-[11px]">#</span>}>Tags</SectionLabel>
          <div className="flex flex-wrap gap-1.5">
            {task.tags.map((t) => (
              <span key={t.id} className="inline-flex items-center gap-1 rounded-full border border-line bg-surface-2 py-0.5 pl-2.5 pr-1 text-[12px] text-ink-2">
                #{t.name}
                <button
                  type="button"
                  aria-label={`Remove tag ${t.name}`}
                  onClick={() => {
                    const next = task.tags.filter((x) => x.id !== t.id).map((x) => x.name);
                    setTagsText(next.join(", "));
                    patch.mutate({ tags: next });
                  }}
                  className="flex h-4 w-4 items-center justify-center rounded-full text-muted hover:bg-line hover:text-ink"
                >
                  <X className="h-2.5 w-2.5" />
                </button>
              </span>
            ))}
          </div>
          <Input
            className="mt-2"
            value={tagsText}
            onChange={(e) => setTagsText(e.target.value)}
            onBlur={() => commitTags()}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                (e.target as HTMLInputElement).blur();
              }
            }}
            placeholder="deep-work, writing, errand (comma separated)"
          />
        </section>

        {/* Subtasks */}
        <section className="mt-5">
          <SectionLabel
            icon={<CheckCircle2 />}
            right={
              (task.subtask_counts?.total ?? 0) > 0 ? (
                <span className="mono text-[10.5px] text-muted">
                  {task.subtask_counts.done}/{task.subtask_counts.total} done
                </span>
              ) : null
            }
          >
            Subtasks
          </SectionLabel>
          {(task.subtask_counts?.total ?? 0) > 0 ? (
            <div className="mb-2 h-1 w-full overflow-hidden rounded-full bg-surface-2">
              <div
                className="h-full rounded-full bg-pine transition-all"
                style={{ width: `${Math.round(((task.subtask_counts?.done ?? 0) / Math.max(1, task.subtask_counts?.total ?? 1)) * 100)}%` }}
              />
            </div>
          ) : null}
          <ul className="space-y-1">
            {(task.subtasks ?? []).map((s) => {
              const done = s.status === "completed";
              return (
                <li key={s.id} className="group flex items-center gap-2 rounded-lg px-1 py-1 hover:bg-surface-2/70">
                  <button
                    type="button"
                    aria-label={done ? `Restore subtask ${s.title}` : `Complete subtask ${s.title}`}
                    onClick={() => subtaskAction.mutate({ id: s.id, action: done ? "restore" : "complete" })}
                    className={cn(
                      "flex h-[16px] w-[16px] shrink-0 items-center justify-center rounded-full border-2 transition-colors",
                      done ? "border-pine bg-pine text-white" : "border-line-strong hover:border-pine",
                    )}
                  >
                    {done ? <Check className="h-2.5 w-2.5" strokeWidth={3} /> : null}
                  </button>
                  <span className={cn("flex-1 text-[13px]", done ? "text-muted line-through" : "text-ink")}>{s.title}</span>
                  <button
                    type="button"
                    aria-label={`Delete subtask ${s.title}`}
                    onClick={() => subtaskAction.mutate({ id: s.id, action: "delete" })}
                    className="rounded p-1 text-muted opacity-0 transition-opacity hover:text-danger group-hover:opacity-100"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </li>
              );
            })}
          </ul>
          {/* Add a subtask */}
          <form
            className="mt-2 flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              const value = newSubtask.trim();
              if (!value) return;
              addSubtask.mutate(value, { onSuccess: () => setNewSubtask("") });
            }}
          >
            <Input
              value={newSubtask}
              onChange={(e) => setNewSubtask(e.target.value)}
              placeholder="Break it down — add a subtask…"
              maxLength={300}
              aria-label="New subtask title"
            />
            <Button type="submit" variant="outline" size="sm" loading={addSubtask.isPending} disabled={!newSubtask.trim()}>
              <Plus className="h-3.5 w-3.5" /> Add
            </Button>
          </form>
        </section>

        {/* Dependencies */}
        <section className="mt-5">
          <SectionLabel icon={<Link2 />}>Dependencies</SectionLabel>
          {deps.length === 0 && task.blocks.length === 0 ? (
            <p className="mb-2 text-[12.5px] text-muted">Nothing blocks this task, and it doesn&apos;t block anything else.</p>
          ) : null}
          {/* Tasks this one waits for */}
          {deps.length > 0 ? (
            <div className="mb-2">
              <div className="mb-1 text-[11px] font-medium text-muted">Waiting on</div>
              <ul className="space-y-1">
                {deps.map((d) => (
                  <li key={d.id} className="flex items-center gap-2 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-[13px]">
                    {d.status === "completed" ? <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-pine" /> : <Circle className="h-3.5 w-3.5 shrink-0 text-amber" />}
                    <button type="button" onClick={() => openTask(d.id)} className="flex-1 truncate text-left text-ink hover:text-orange hover:underline">
                      {d.title}
                    </button>
                    <span className="mono text-[10.5px] text-muted">{d.status === "completed" ? "done" : d.due_at ? formatDue(d.due_at, { compact: true }) : "open"}</span>
                    <button
                      type="button"
                      aria-label={`Remove dependency on ${d.title}`}
                      onClick={() => setDependencies.mutate(deps.filter((x) => x.id !== d.id).map((x) => x.id))}
                      className="rounded p-0.5 text-muted hover:text-danger"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {/* Add a prerequisite. The empty first option is always selected, so the list acts like a button. */}
          <div className="flex gap-2">
            <Select
              value={depToAdd}
              onFocus={() => void loadCandidateDeps()}
              onChange={(e) => {
                const value = e.target.value;
                setDepToAdd("");
                if (value) setDependencies.mutate([...deps.map((d) => d.id), value]);
              }}
              aria-label="Add a prerequisite task"
            >
              <option value="">{loadingDeps ? "Loading tasks…" : "Add a prerequisite…"}</option>
              {candidates.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.priority_code} · {c.title}
                </option>
              ))}
            </Select>
          </div>
          {/* Tasks that wait for this one */}
          {task.blocks.length > 0 ? (
            <div className="mt-3">
              <div className="mb-1 text-[11px] font-medium text-muted">Blocks</div>
              <div className="flex flex-wrap gap-1.5">
                {task.blocks.map((b) => (
                  <button
                    key={b.id}
                    type="button"
                    onClick={() => openTask(b.id)}
                    className="rounded-full border border-line bg-surface px-2.5 py-0.5 text-[12px] text-ink-2 hover:border-line-strong hover:text-ink"
                  >
                    {b.title}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </section>

        {/* Attachments */}
        <section className="mt-5">
          <SectionLabel
            icon={<Paperclip />}
            right={
              <Button variant="outline" size="xs" onClick={() => fileRef.current?.click()} loading={uploadAttachment.isPending}>
                <Upload className="h-3 w-3" /> Upload
              </Button>
            }
          >
            Attachments
          </SectionLabel>
          <input
            ref={fileRef}
            type="file"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              // Clearing the input lets the user pick the same file again.
              e.target.value = "";
              if (file) uploadAttachment.mutate(file);
            }}
          />
          {task.attachments.length === 0 ? (
            <p className="text-[12.5px] text-muted">Drop in briefs, screenshots or documents (up to 15 MB each).</p>
          ) : (
            <ul className="space-y-1">
              {task.attachments.map((a) => (
                <li key={a.id} className="flex items-center gap-2 rounded-lg border border-line bg-surface px-2.5 py-1.5">
                  <Paperclip className="h-3.5 w-3.5 shrink-0 text-muted" />
                  <a href={attachmentUrl(a.id)} target="_blank" rel="noreferrer" className="min-w-0 flex-1 truncate text-[13px] text-ink hover:text-orange hover:underline">
                    {a.filename}
                  </a>
                  <span className="mono shrink-0 text-[10.5px] text-muted">{formatBytes(a.size_bytes)}</span>
                  <button
                    type="button"
                    aria-label={`Delete attachment ${a.filename}`}
                    onClick={() => removeAttachment.mutate(a.id)}
                    className="rounded p-0.5 text-muted hover:text-danger"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Linked job */}
        {task.job_application ? (
          <section className="mt-5">
            <SectionLabel icon={<Layers />}>Linked application</SectionLabel>
            <Link
              href={`/jobs?job=${task.job_application.id}`}
              onClick={closeTask}
              className="flex items-center justify-between rounded-xl border border-line bg-surface px-3 py-2.5 text-[13px] transition-colors hover:border-line-strong"
            >
              <span className="min-w-0">
                <span className="block truncate font-medium text-ink">{task.job_application.role}</span>
                <span className="block truncate text-[11.5px] text-muted">{task.job_application.company}</span>
              </span>
              <span className="mono text-[10.5px] uppercase tracking-wider text-pine">{task.job_application.stage.replace(/_/g, " ")}</span>
            </Link>
          </section>
        ) : null}

        {/* Activity */}
        <section className="mt-5">
          <SectionLabel icon={<History />}>Activity</SectionLabel>
          {task.activity && task.activity.length > 0 ? (
            <ol className="relative space-y-2.5 border-l border-line pl-4">
              {task.activity.map((a) => (
                <li key={a.id} className="relative">
                  <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full border-2 border-surface bg-line-strong" />
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-[12.5px] font-medium text-ink-2">{humanizeAction(a.action)}</span>
                    <span className="mono shrink-0 text-[10.5px] text-muted">{relativeTime(a.created_at)}</span>
                  </div>
                  {a.detail ? <p className="text-[12px] leading-snug text-muted">{a.detail}</p> : null}
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-[12.5px] text-muted">No activity recorded yet.</p>
          )}
        </section>

        {/* AI priority explanation */}
        <section className="mt-6 rounded-2xl border border-line bg-surface-2/50 p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-surface text-ink-2 [&_svg]:h-3.5 [&_svg]:w-3.5">
                {task.priority_source === "ai" ? <Brain /> : <Layers />}
              </span>
              <div>
                <div className="text-[12.5px] font-semibold text-ink">Why this priority?</div>
                <div className="text-[11px] text-muted">
                  {task.priority_override
                    ? "You set this manually — TaskPilot won't change it."
                    : task.priority_source === "ai"
                      ? "AI suggestion + rule score (hybrid engine)."
                      : "Computed by the rule engine from real task signals."}
                </div>
              </div>
            </div>
            <div className="text-right">
              <div className={cn("mono text-[12px] font-semibold", meta.color)}>
                {meta.code} · {meta.label}
              </div>
              {task.priority_score !== null ? <div className="mono text-[10.5px] text-muted">score {Math.round(task.priority_score)}</div> : null}
            </div>
          </div>

          {task.priority_explanation ? <p className="mt-2.5 text-[12.5px] leading-relaxed text-ink-2">{task.priority_explanation}</p> : null}

          {Array.isArray(task.priority_factors) && task.priority_factors.length > 0 ? (
            <ul className="mt-2 divide-y divide-line/70 border-t border-line/70 pt-1">
              {task.priority_factors.slice(0, 8).map((f, i) => (
                <FactorRow key={i} f={f} index={i} />
              ))}
            </ul>
          ) : null}

          {/* The AI's own suggestion, with a button to accept it if it is not in use */}
          {task.ai_suggested_priority !== null && task.ai_suggested_priority !== undefined ? (
            <div className="mt-3 flex flex-wrap items-start justify-between gap-2 rounded-xl border border-aster/20 bg-aster-soft/50 px-3 py-2.5">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-aster">
                  <Sparkles className="h-3.5 w-3.5" />
                  AI suggestion · {engineMeta?.code} {engineMeta?.label}
                  {task.ai_suggested_priority === task.priority && !task.priority_override ? <span className="font-normal opacity-80">(already applied)</span> : null}
                </div>
                {task.ai_priority_reason ? <p className="mt-1 text-[12px] leading-snug text-ink-2">{task.ai_priority_reason}</p> : null}
                {task.ai_suggested_priority !== task.priority || task.priority_override ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    <Button size="xs" variant="outline" onClick={() => overridePriority.mutate(task.ai_suggested_priority as number)} loading={overridePriority.isPending}>
                      Accept AI suggestion
                    </Button>
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}

        </section>

        {/* Footer meta */}
        <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line pt-3 text-[11px] text-muted">
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3" /> Created {formatDueShort(task.created_at)}
          </span>
          {task.completed_at ? (
            <span className="inline-flex items-center gap-1">
              <CheckCircle2 className="h-3 w-3" /> Completed {formatDueShort(task.completed_at)}
            </span>
          ) : null}
          {task.estimate_minutes ? <span>Estimate {task.estimate_minutes}m</span> : null}
          <span className="mono">source: {task.source}</span>
        </div>
      </div>

      {/* Sticky footer actions */}
      <div className="flex items-center justify-between gap-2 border-t border-line bg-surface px-5 py-3">
        <div className="flex items-center gap-1.5">
          {!completed && !archived ? (
            <Button variant="pine" size="sm" onClick={() => complete.mutate(undefined as never)} loading={complete.isPending}>
              <Check className="h-3.5 w-3.5" /> Complete
            </Button>
          ) : (
            <Button variant="outline" size="sm" onClick={() => restore.mutate(undefined as never)} loading={restore.isPending}>
              <Play className="h-3.5 w-3.5" /> Restore
            </Button>
          )}
          {archived ? (
            <Button variant="ghost" size="sm" onClick={() => unarchive.mutate(undefined as never)}>
              <ArchiveRestore className="h-3.5 w-3.5" /> Unarchive
            </Button>
          ) : (
            <Button variant="ghost" size="sm" onClick={() => archive.mutate(undefined as never)} loading={archive.isPending}>
              <Archive className="h-3.5 w-3.5" /> Archive
            </Button>
          )}
        </div>
        <Button variant="ghost" size="sm" className="text-danger hover:bg-danger/10" onClick={() => remove.mutate(undefined as never)}>
          <Trash2 className="h-3.5 w-3.5" /> Delete
        </Button>
      </div>

    </>
  );
}

/** Opens the sheet for the selected task. The app shell mounts it once. */
export function TaskSheet() {
  const selectedTaskId = useUI((s) => s.selectedTaskId);
  const closeTask = useUI((s) => s.closeTask);
  return (
    <Sheet open={!!selectedTaskId} onOpenChange={(open) => (open ? undefined : closeTask())} ariaLabel="Task details">
      {selectedTaskId ? <TaskSheetInner key={selectedTaskId} taskId={selectedTaskId} /> : null}
    </Sheet>
  );
}
