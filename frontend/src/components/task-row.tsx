"use client";

/**
 * One task in a list: complete button, title, details and a menu. Clicking the row opens the task sheet.
 * Used by TaskWorkspace (list and board) and the dashboard. SortableTaskRow adds drag and drop.
 */

import * as React from "react";
import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import {
  Archive,
  ArchiveRestore,
  Brain,
  Check,
  Copy,
  ExternalLink,
  Flame,
  GripVertical,
  Link2,
  MessageSquareText,
  MoreHorizontal,
  Paperclip,
  PencilLine,
  Repeat,
  RotateCcw,
  Trash2,
  Undo2,
} from "lucide-react";
import type { Task } from "@/lib/types";
import { api } from "@/lib/api";
import { useTaskAction } from "@/lib/hooks";
import { useTrashedToast } from "@/lib/trash";
import { cn, doneMessage, formatDue, FREQ_LABELS, linkHost, priorityMeta } from "@/lib/utils";
import { Button, PriorityTicks } from "@/components/ui";
import { Menu, Tip } from "@/components/ui/overlays";
import { SelectBox } from "@/components/selection";
import { useUI } from "@/stores/ui";

// `selectable` shows the tick box, but only if `onToggleSelect` is given too. `dense` is the smaller version without
// the description.
interface TaskRowProps {
  task: Task;
  selected?: boolean;
  onToggleSelect?: (id: string, shiftKey: boolean) => void;
  selectable?: boolean;
  dragHandleProps?: Record<string, unknown>;
  dragging?: boolean;
  className?: string;
  dense?: boolean;
  showCategory?: boolean;
}

/** Due date of a task. Without one, it shows the AI's suggested date, clearly marked as a suggestion. */
function DueChip({ task }: { task: Task }) {
  if (!task.due_at) {
    if (task.suggested_due_at && task.status === "active") {
      return (
        <span className="inline-flex items-center gap-1 text-[12px] text-amber" title={`Suggested: ${task.suggested_due_reason || ""}`}>
          <span className="h-1.5 w-1.5 rounded-full bg-amber" />
          Suggested {formatDue(task.suggested_due_at, { compact: true })}
        </span>
      );
    }
    return null;
  }
  const overdue = task.is_overdue && task.status === "active";
  return (
    <span
      className={cn(
        "mono inline-flex items-center gap-1 text-[11.5px] tracking-tight",
        overdue ? "font-semibold text-orange" : task.status === "completed" ? "text-muted" : "text-ink-2",
      )}
      title={new Date(task.due_at).toLocaleString()}
    >
      {overdue ? <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-orange" /> : null}
      {overdue ? "Overdue · " : ""}
      {formatDue(task.due_at)}
    </span>
  );
}

/** The row. Its actions call the API and refresh all task data (see useTaskAction). */
export function TaskRow({
  task,
  selected = false,
  onToggleSelect,
  selectable = true,
  dragHandleProps,
  dragging = false,
  className,
  dense = false,
  showCategory = true,
}: TaskRowProps) {
  const openTask = useUI((s) => s.openTask);
  const trashed = useTrashedToast();
  const meta = priorityMeta(task.priority);
  const completed = task.status === "completed";
  const archived = task.status === "archived";

  const complete = useTaskAction(() => api.post<Task>(`/tasks/${task.id}/complete`), { success: doneMessage });
  const restore = useTaskAction(() => api.post<Task>(`/tasks/${task.id}/restore`), { success: "Task restored." });
  const archive = useTaskAction(() => api.post<Task>(`/tasks/${task.id}/archive`), { success: "Task archived." });
  const unarchive = useTaskAction(() => api.post<Task>(`/tasks/${task.id}/unarchive`), { success: "Task moved back to open." });
  const duplicate = useTaskAction(() => api.post<Task>(`/tasks/${task.id}/duplicate`), { success: "Task duplicated." });
  // Delete moves the task to the trash. The toast with "Undo" replaces the normal success message, so return null here.
  const remove = useTaskAction(() => api.del(`/tasks/${task.id}`), {
    success: () => {
      trashed("Task moved to Trash.", { task_ids: [task.id] });
      return null;
    },
  });

  // Stops double clicks on the complete button while a status change is running.
  const busy = complete.isPending || restore.isPending || archive.isPending || unarchive.isPending;

  // The whole row is clickable, so its buttons must stop the click from also opening the task.
  const toggleDone = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (completed || archived) restore.mutate(undefined as never);
    else complete.mutate(undefined as never);
  };

  return (
    <>
      <div
        data-testid="task-row"
        data-task-id={task.id}
        className={cn(
          "group relative flex items-start gap-2.5 rounded-xl border bg-surface px-2.5 transition-all",
          dense ? "py-1.5" : "py-2",
          selected ? "border-orange/60 bg-orange-soft/40 ring-1 ring-orange/25" : "border-line hover:border-line-strong hover:shadow-[var(--shadow-card)]",
          dragging && "z-10 opacity-70 shadow-[var(--shadow-pop)]",
          completed && "bg-surface-2/60",
          className,
        )}
        onClick={() => openTask(task.id)}
        role="button"
        tabIndex={-1}
      >
        {/* Drag handle, only in lists that can be reordered */}
        {dragHandleProps ? (
          <button
            type="button"
            aria-label="Reorder task"
            className="-ml-1 flex h-5 w-4 shrink-0 cursor-grab touch-none items-center justify-center rounded text-muted/50 opacity-0 transition-opacity hover:text-ink group-hover:opacity-100 focus-visible:opacity-100 active:cursor-grabbing"
            onClick={(e) => e.stopPropagation()}
            {...dragHandleProps}
          >
            <GripVertical className="h-3.5 w-3.5" />
          </button>
        ) : null}

        {/* Tick box for bulk actions */}
        {selectable && onToggleSelect ? (
          <SelectBox
            checked={selected}
            label={selected ? `Deselect ${task.title}` : `Select ${task.title}`}
            onToggle={(shiftKey) => onToggleSelect(task.id, shiftKey)}
            className="mt-0.5"
          />
        ) : null}

        {/* Complete or restore */}
        <button
          type="button"
          aria-label={completed || archived ? `Restore ${task.title}` : `Complete ${task.title}`}
          disabled={busy}
          onClick={toggleDone}
          className={cn(
            "mt-0.5 flex h-[19px] w-[19px] shrink-0 items-center justify-center rounded-full border-2 transition-all",
            completed || archived
              ? "border-pine bg-pine text-white"
              : cn("border-line-strong bg-surface hover:bg-pine-soft", meta.color.replace("text-", "hover:border-")),
            busy && "opacity-50",
          )}
        >
          {completed || archived ? <Check className="h-3 w-3" strokeWidth={3.2} /> : null}
        </button>

        <div className="flex min-w-0 flex-1 items-start gap-2">
          {/* The details sit next to the title when there is room, and below it otherwise. */}
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1">
            <div className="min-w-0 flex-[1_1_220px]">
              <p
                className={cn(
                  "text-[13.5px] font-medium leading-snug tracking-[-0.005em] text-ink",
                  completed && "text-muted line-through decoration-muted/50",
                  archived && "text-ink-2",
                )}
              >
                {task.title}
              </p>
              {task.description && !dense ? (
                <p className="line-clamp-1 text-[12px] leading-snug text-muted">{task.description}</p>
              ) : null}
            </div>
            <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                <PriorityTicks priority={task.priority} />
                <span className={cn("mono text-[10.5px] font-medium uppercase tracking-wider", meta.color)} title={task.priority_explanation || ""}>
                  {meta.code}
                </span>
                {showCategory && task.category ? (
                  <span className="inline-flex items-center gap-1.5 text-[12px] text-ink-2">
                    <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: task.category.color }} />
                    {task.category.name}
                  </span>
                ) : null}
                <DueChip task={task} />
                {task.link ? (
                  <a
                    href={task.link}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={task.link}
                    onClick={(e) => e.stopPropagation()}
                    className="inline-flex max-w-[160px] items-center gap-1 text-[11.5px] text-muted hover:text-orange hover:underline"
                  >
                    <ExternalLink className="h-3 w-3 shrink-0" /> <span className="truncate">{linkHost(task.link)}</span>
                  </a>
                ) : null}
                {task.recurrence ? (
                  <span className="inline-flex items-center gap-1 text-[11px] text-muted">
                    <Repeat className="h-3 w-3" /> {FREQ_LABELS[task.recurrence.freq] ?? "Repeats"}
                  </span>
                ) : null}
                {task.streak?.current ? (
                  <Tip label={`Done ${task.streak.current} in a row. Best: ${task.streak.best}`}>
                    <span aria-label={`Streak ${task.streak.current}`} className="mono inline-flex items-center gap-0.5 text-[11.5px] font-semibold text-orange">
                      <Flame className="h-3.5 w-3.5" /> {task.streak.current}
                    </span>
                  </Tip>
                ) : null}
                {task.tags.slice(0, 3).map((t) => (
                  <span key={t.id} className="rounded-md bg-surface-2 px-1.5 py-0.5 text-[11px] text-muted">
                    #{t.name}
                  </span>
                ))}
                {task.tags.length > 3 ? <span className="text-[11px] text-muted">+{task.tags.length - 3}</span> : null}
                {(task.subtask_counts?.total ?? 0) > 0 ? (
                  <span className="mono inline-flex items-center gap-1 text-[11px] text-muted">
                    <Check className="h-3 w-3" /> {task.subtask_counts.done}/{task.subtask_counts.total}
                  </span>
                ) : null}
                {(task.attachments?.length ?? 0) > 0 ? (
                  <span className="mono inline-flex items-center gap-1 text-[11px] text-muted">
                    <Paperclip className="h-3 w-3" /> {task.attachments.length}
                  </span>
                ) : null}
                {task.blocked ? (
                  <Tip label="Waiting on a prerequisite task">
                    <span className="inline-flex items-center gap-1 text-[11px] font-medium text-amber">
                      <Link2 className="h-3 w-3" /> Blocked
                    </span>
                  </Tip>
                ) : null}
                {task.priority_override ? (
                  <Tip label="You set this priority">
                    <span className="text-muted">
                      <PencilLine className="h-3 w-3" /> <span className="sr-only">You set this</span>
                    </span>
                  </Tip>
                ) : task.priority_source === "ai" ? (
                  <Tip label="Priority suggested by AI">
                    <span className="text-aster">
                      <Brain className="h-3 w-3" /> <span className="sr-only">AI suggested</span>
                    </span>
                  </Tip>
                ) : null}
                {task.source === "nl" && task.ai_meta?.used_ai ? (
                  <Tip label="Captured from natural language">
                    <span className="inline-flex items-center text-[11px] text-muted">
                      <MessageSquareText className="h-3 w-3" />
                    </span>
                  </Tip>
                ) : null}
                {task.job_application ? (
                  <span className="inline-flex items-center gap-1 text-[11px] text-pine">
                    <span className="h-1 w-1 rounded-full bg-pine" />
                    {task.job_application.company}
                  </span>
                ) : null}
            </div>
          </div>

            {/* Restore and "more actions" menu. Clicks here must not open the task. */}
            <div className="-my-0.5 flex shrink-0 items-center gap-0.5" onClick={(e) => e.stopPropagation()}>
              {completed || archived ? (
                <Tip label="Restore to open tasks">
                  <Button variant="ghost" size="icon-sm" aria-label="Restore task" onClick={() => restore.mutate(undefined as never)}>
                    <RotateCcw className="h-3.5 w-3.5" />
                  </Button>
                </Tip>
              ) : null}
              <Menu
                trigger={
                  <button
                    type="button"
                    aria-label={`More actions for ${task.title}`}
                    className="flex h-7 w-7 items-center justify-center rounded-full text-muted transition-colors hover:bg-surface-2 hover:text-ink"
                  >
                    <MoreHorizontal className="h-4 w-4" />
                  </button>
                }
                items={[
                  { label: "Open details", icon: <PencilLine />, onSelect: () => openTask(task.id), hint: "↵" },
                  completed || archived
                    ? { label: "Restore", icon: <Undo2 />, onSelect: () => restore.mutate(undefined as never) }
                    : { label: "Mark complete", icon: <Check />, onSelect: () => complete.mutate(undefined as never) },
                  archived
                    ? { label: "Unarchive", icon: <ArchiveRestore />, onSelect: () => unarchive.mutate(undefined as never) }
                    : { label: "Archive", icon: <Archive />, onSelect: () => archive.mutate(undefined as never) },
                  { label: "Duplicate", icon: <Copy />, onSelect: () => duplicate.mutate(undefined as never) },
                  { label: "Delete", icon: <Trash2 />, danger: true, separatorBefore: true, onSelect: () => remove.mutate(undefined as never) },
                ]}
              />
            </div>
        </div>
      </div>
    </>
  );
}

/**
 * A TaskRow that can be dragged. Only the handle starts a drag, so clicking and scrolling on the row still work.
 * Must be inside a SortableContext (see TaskWorkspace).
 */
export function SortableTaskRow(props: TaskRowProps & { id: string; disabled?: boolean }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: props.id,
    disabled: props.disabled,
  });
  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
  };
  return (
    <div ref={setNodeRef} style={style} className={cn(isDragging && "relative z-20")}>
      <TaskRow {...props} dragging={isDragging} dragHandleProps={{ ...attributes, ...listeners }} />
    </div>
  );
}
