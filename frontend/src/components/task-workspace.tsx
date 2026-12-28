"use client";

import * as React from "react";
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import {
  Archive,
  ArchiveRestore,
  CalendarDays,
  CheckCircle2,
  Columns3,
  Inbox,
  List,
  Plus,
  RotateCcw,
  Search,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useCategories, useRefreshTasks, useTasks } from "@/lib/hooks";
import type { Task, TaskListOut } from "@/lib/types";
import { cn, PRIORITIES } from "@/lib/utils";
import { Button, EmptyState, ErrorState, Input, Segmented, Select, Skeleton } from "@/components/ui";
import { ConfirmDialog } from "@/components/ui/overlays";
import { PageHeader } from "@/components/page-header";
import { SortableTaskRow, TaskRow } from "@/components/task-row";
import { MonthCalendar } from "@/components/month-calendar";
import { useUI, type ViewMode } from "@/stores/ui";

const DEFAULT_SORT: Record<string, string> = {
  today: "due",
  upcoming: "due",
  high_priority: "priority",
  finished: "completed",
  archived: "manual",
};

const EMPTY_COPY: Record<string, { icon: React.ReactNode; title: string; description: string }> = {
  inbox: {
    icon: <Inbox className="h-5 w-5" />,
    title: "Inbox zero",
    description: "Nothing waiting to be scheduled. Capture something new in natural language and it will land here.",
  },
  today: {
    icon: <CheckCircle2 className="h-5 w-5" />,
    title: "Today is clear",
    description: "No tasks are due before midnight. Pull something forward from Upcoming, or enjoy the quiet.",
  },
  upcoming: {
    icon: <CalendarDays className="h-5 w-5" />,
    title: "Nothing scheduled ahead",
    description: "Tasks with a future due date show up here so you can see the week before it arrives.",
  },
  high_priority: {
    icon: <CheckCircle2 className="h-5 w-5" />,
    title: "No high-priority tasks",
    description: "Nothing is rated P0 or P1 right now — the priority engine will surface work here as deadlines approach.",
  },
  all: {
    icon: <List className="h-5 w-5" />,
    title: "No open tasks",
    description: "Add your first task, or paste a brain-dump into Quick capture and let TaskPilot sort it out.",
  },
  finished: {
    icon: <CheckCircle2 className="h-5 w-5" />,
    title: "Nothing finished yet",
    description: "Completed tasks land here with a one-click restore.",
  },
  archived: {
    icon: <Archive className="h-5 w-5" />,
    title: "No archived tasks",
    description: "Archive tasks you want out of the way without deleting them.",
  },
};

export interface TaskWorkspaceProps {
  /** Key used for remembering the chosen view mode + empty-state copy. */
  viewKey: string;
  /** Backend `view` parameter: inbox | today | upcoming | high_priority | all | finished | archived. */
  apiView: string;
  eyebrow: string;
  title: React.ReactNode;
  description: string;
  /** When set, the list is locked to a single category slug. */
  categorySlug?: string;
  /** Optional extra filter for the backend (e.g. status=active for a category view). */
  status?: string;
  defaultMode?: ViewMode;
  hideViewSwitch?: boolean;
}

export function TaskWorkspace({
  viewKey,
  apiView,
  eyebrow,
  title,
  description,
  categorySlug,
  status,
  defaultMode = "list",
  hideViewSwitch = false,
}: TaskWorkspaceProps) {
  const [searchInput, setSearchInput] = React.useState("");
  const [search, setSearch] = React.useState("");
  const [priorities, setPriorities] = React.useState<number[]>([]);
  const [sort, setSort] = React.useState("");
  const [category, setCategory] = React.useState("");
  const [selected, setSelected] = React.useState<Set<string>>(new Set());
  const [confirmBulkDelete, setConfirmBulkDelete] = React.useState(false);
  const [localOrder, setLocalOrder] = React.useState<string[] | null>(null);

  const storedMode = useUI((s) => s.viewModes[viewKey]);
  const setViewMode = useUI((s) => s.setViewMode);
  const setQuickAddOpen = useUI((s) => s.setQuickAddOpen);
  const openTask = useUI((s) => s.openTask);
  const mode: ViewMode = storedMode ?? defaultMode;

  const categories = useCategories();
  const refresh = useRefreshTasks();

  React.useEffect(() => {
    const t = window.setTimeout(() => setSearch(searchInput.trim()), 220);
    return () => window.clearTimeout(t);
  }, [searchInput]);

  const query = useTasks({
    view: apiView,
    search: search || undefined,
    priority: priorities.length ? [...priorities].sort().join(",") : undefined,
    category: categorySlug || category || undefined,
    sort: sort || undefined,
    status,
    limit: 500,
  });

  const items = query.data?.items ?? [];
  const effectiveSort = sort || DEFAULT_SORT[apiView] || "manual";
  const canReorder = effectiveSort === "manual" && !search;

  // Reset transient state when the underlying set changes identity (view switch, refetch after reorder).
  const itemsRef = React.useRef<Task[]>(items);
  itemsRef.current = items;
  React.useEffect(() => {
    setLocalOrder(null);
  }, [query.dataUpdatedAt]);

  const ordered = React.useMemo(() => {
    if (!localOrder) return items;
    const idx = new Map(localOrder.map((id, i) => [id, i]));
    return [...items].sort((a, b) => (idx.get(a.id) ?? 1e9) - (idx.get(b.id) ?? 1e9));
  }, [items, localOrder]);

  // Drop selections for tasks that are no longer visible.
  React.useEffect(() => {
    setSelected((prev) => {
      if (prev.size === 0) return prev;
      const visible = new Set(items.map((t) => t.id));
      let changed = false;
      const next = new Set<string>();
      for (const id of prev) {
        if (visible.has(id)) next.add(id);
        else changed = true;
      }
      return changed ? next : prev;
    });
  }, [items]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const isFinished = apiView === "finished";
  const isArchived = apiView === "archived";

  function toggleSelect(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function onDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = ordered.findIndex((t) => t.id === active.id);
    const newIndex = ordered.findIndex((t) => t.id === over.id);
    if (oldIndex < 0 || newIndex < 0) return;
    const moved = arrayMove(ordered, oldIndex, newIndex);
    setLocalOrder(moved.map((t) => t.id));
    try {
      await api.post("/tasks/reorder", { ids: moved.map((t) => t.id) });
      refresh();
    } catch (err) {
      setLocalOrder(null);
      toast.error(`Couldn't reorder: ${errorMessage(err)}`);
    }
  }

  const bulk = useBulkMutation(viewKey, () => {
    setSelected(new Set());
    setLocalOrder(null);
    refresh();
  });

  function runBulk(action: string, extra: Record<string, unknown> = {}) {
    const ids = Array.from(selected);
    if (!ids.length) return;
    bulk.mutate({ ids, action, ...extra });
  }

  function clearFilters() {
    setSearchInput("");
    setSearch("");
    setPriorities([]);
    setCategory("");
    setSort("");
  }

  const hasFilters = !!(search || priorities.length || category || sort);

  const empty = EMPTY_COPY[viewKey] ?? EMPTY_COPY.all;
  const total = query.data?.total ?? 0;

  return (
    <div>
      <PageHeader
        eyebrow={eyebrow}
        title={title}
        description={description}
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => setQuickAddOpen(true, "task")}>
              <Plus className="h-3.5 w-3.5" /> New task
            </Button>
            <Button variant="signal" size="sm" onClick={() => setQuickAddOpen(true, "capture")}>
              <Wand2 className="h-3.5 w-3.5" /> Quick capture
            </Button>
          </>
        }
      />

      {/* Toolbar */}
      <div className="mb-4 flex flex-col gap-3 rounded-2xl border border-line bg-surface p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[200px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <Input
              data-page-search
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Filter by title, description or notes…"
              className="h-9 pl-8 pr-8"
              aria-label="Search tasks"
            />
            {searchInput ? (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => setSearchInput("")}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-muted hover:text-ink"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            ) : null}
          </div>

          {!categorySlug ? (
            <Select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              aria-label="Filter by category"
              className="h-9 w-auto min-w-[150px] max-w-[190px]"
            >
              <option value="">All categories</option>
              {(categories.data ?? []).map((c) => (
                <option key={c.id} value={c.slug}>
                  {c.name}
                </option>
              ))}
            </Select>
          ) : null}

          <Select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            aria-label="Sort tasks"
            className="h-9 w-auto min-w-[150px]"
          >
            <option value="">Default order</option>
            <option value="manual">Manual (drag to reorder)</option>
            <option value="priority">Priority</option>
            <option value="due">Due date</option>
            <option value="created">Newest first</option>
            <option value="title">Title A–Z</option>
            <option value="completed">Recently completed</option>
          </Select>

          {!hideViewSwitch ? (
            <Segmented<ViewMode>
              value={mode}
              onChange={(v) => setViewMode(viewKey, v)}
              ariaLabel="Switch view"
              options={[
                { value: "list", label: <><List className="h-3.5 w-3.5" /> List</>, title: "List view" },
                { value: "board", label: <><Columns3 className="h-3.5 w-3.5" /> Board</>, title: "Board view by priority" },
                { value: "calendar", label: <><CalendarDays className="h-3.5 w-3.5" /> Calendar</>, title: "Calendar view" },
              ]}
            />
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Filter by priority">
            <button
              type="button"
              onClick={() => setPriorities([])}
              className={cn(
                "h-7 rounded-full border px-2.5 text-[11.5px] font-medium transition-colors",
                priorities.length === 0 ? "border-ink bg-ink text-paper" : "border-line bg-surface text-muted hover:text-ink",
              )}
            >
              All priorities
            </button>
            {PRIORITIES.map((p, i) => {
              const active = priorities.includes(i);
              return (
                <button
                  key={p.code}
                  type="button"
                  aria-pressed={active}
                  title={p.description}
                  onClick={() =>
                    setPriorities((prev) => (prev.includes(i) ? prev.filter((x) => x !== i) : [...prev, i]))
                  }
                  className={cn(
                    "mono inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-medium transition-colors",
                    active ? p.bg + " ring-2 ring-orange/25" : "border-line bg-surface text-muted hover:border-line-strong hover:text-ink",
                  )}
                >
                  <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: p.hex }} />
                  {p.code}
                </button>
              );
            })}
          </div>
          <div className="ml-auto flex items-center gap-2 text-[12px] text-muted">
            {query.data ? (
              <span className="mono">
                {total} task{total === 1 ? "" : "s"}
                {hasFilters ? " matching" : ""}
              </span>
            ) : null}
            {hasFilters ? (
              <button type="button" onClick={clearFilters} className="text-[12px] font-medium text-orange hover:underline">
                Clear filters
              </button>
            ) : null}
          </div>
        </div>
      </div>

      {/* Content */}
      {query.isLoading ? (
        <div className="space-y-2" aria-busy="true" aria-label="Loading tasks">
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="flex items-start gap-3 rounded-xl border border-line bg-surface px-3 py-3">
              <Skeleton className="h-5 w-5 rounded-full" />
              <div className="flex-1 space-y-2">
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-3 w-1/3" />
              </div>
            </div>
          ))}
        </div>
      ) : query.isError ? (
        <ErrorState message={errorMessage(query.error)} onRetry={() => void query.refetch()} />
      ) : ordered.length === 0 ? (
        hasFilters ? (
          <EmptyState
            icon={<Search className="h-5 w-5" />}
            title="No tasks match these filters"
            description="Try a different search, priority or category — or clear the filters to see everything."
            action={
              <Button variant="outline" size="sm" onClick={clearFilters}>
                Clear filters
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={empty.icon}
            title={empty.title}
            description={empty.description}
            action={
              <div className="flex flex-wrap justify-center gap-2">
                <Button variant="outline" size="sm" onClick={() => setQuickAddOpen(true, "task")}>
                  <Plus className="h-3.5 w-3.5" /> New task
                </Button>
                <Button variant="signal" size="sm" onClick={() => setQuickAddOpen(true, "capture")}>
                  <Wand2 className="h-3.5 w-3.5" /> Quick capture
                </Button>
              </div>
            }
          />
        )
      ) : mode === "board" ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {PRIORITIES.map((p, i) => {
            const column = ordered.filter((t) => t.priority === i);
            return (
              <section key={p.code} className="flex min-w-0 flex-col rounded-2xl border border-line bg-surface-2/40 p-2.5" aria-label={`${p.code} ${p.label}`}>
                <div className="mb-2 flex items-center justify-between px-1">
                  <span className={cn("mono inline-flex items-center gap-1.5 text-[11.5px] font-semibold uppercase tracking-wider", p.color)}>
                    <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: p.hex }} />
                    {p.code} · {p.label}
                  </span>
                  <span className="mono rounded-full bg-surface px-1.5 py-0.5 text-[10.5px] text-muted">{column.length}</span>
                </div>
                <div className="space-y-1.5">
                  {column.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-line-strong/70 px-3 py-6 text-center text-[12px] text-muted">Nothing here</div>
                  ) : (
                    column.map((t) => (
                      <TaskRow key={t.id} task={t} dense selected={selected.has(t.id)} onToggleSelect={toggleSelect} />
                    ))
                  )}
                </div>
              </section>
            );
          })}
        </div>
      ) : mode === "calendar" ? (
        <MonthCalendar tasks={ordered} onOpenTask={openTask} />
      ) : (
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={(e) => void onDragEnd(e)}>
          <SortableContext items={ordered.map((t) => t.id)} strategy={verticalListSortingStrategy} disabled={!canReorder}>
            <div className="space-y-1.5">
              {ordered.map((t) =>
                canReorder ? (
                  <SortableTaskRow
                    key={t.id}
                    id={t.id}
                    task={t}
                    selected={selected.has(t.id)}
                    onToggleSelect={toggleSelect}
                  />
                ) : (
                  <TaskRow key={t.id} task={t} selected={selected.has(t.id)} onToggleSelect={toggleSelect} />
                ),
              )}
            </div>
          </SortableContext>
        </DndContext>
      )}

      {mode === "list" && ordered.length > 1 && canReorder ? (
        <p className="mt-3 text-center text-[11.5px] text-muted">Drag the handle on any row to reorder — the order is saved.</p>
      ) : null}

      {/* Bulk action bar */}
      {selected.size > 0 ? (
        <div className="pointer-events-none fixed inset-x-0 bottom-5 z-40 flex justify-center px-4">
          <div className="animate-rise pointer-events-auto flex max-w-full flex-wrap items-center gap-1.5 rounded-2xl border border-line-strong bg-ink px-3 py-2 text-paper shadow-[var(--shadow-pop)]">
            <span className="mono px-1.5 text-[11.5px] font-semibold">{selected.size} selected</span>
            <span className="mx-0.5 h-5 w-px bg-paper/20" aria-hidden />
            {isFinished || isArchived ? (
              <>
                <BulkButton onClick={() => runBulk(isArchived ? "unarchive" : "restore")} disabled={bulk.isPending}>
                  <RotateCcw className="h-3.5 w-3.5" /> Restore
                </BulkButton>
                {isArchived ? (
                  <BulkButton onClick={() => runBulk("restore")} disabled={bulk.isPending}>
                    <ArchiveRestore className="h-3.5 w-3.5" /> Move to open
                  </BulkButton>
                ) : null}
              </>
            ) : (
              <>
                <BulkButton onClick={() => runBulk("complete")} disabled={bulk.isPending}>
                  <CheckCircle2 className="h-3.5 w-3.5" /> Complete
                </BulkButton>
                <BulkButton onClick={() => runBulk("archive")} disabled={bulk.isPending}>
                  <Archive className="h-3.5 w-3.5" /> Archive
                </BulkButton>
                <BulkButton onClick={() => runBulk("today")} disabled={bulk.isPending}>
                  Due today
                </BulkButton>
                <BulkButton onClick={() => runBulk("tomorrow")} disabled={bulk.isPending}>
                  Due tomorrow
                </BulkButton>
                <Select
                  value=""
                  aria-label="Set priority for selected tasks"
                  disabled={bulk.isPending}
                  onChange={(e) => {
                    if (e.target.value === "") return;
                    runBulk("priority", { priority: Number(e.target.value) });
                  }}
                  className="!h-7 !w-auto !rounded-full !border-paper/20 !bg-paper/10 !px-2.5 !text-[12px] !text-paper"
                >
                  <option value="" className="text-ink">Set priority…</option>
                  {PRIORITIES.map((p, i) => (
                    <option key={p.code} value={i} className="text-ink">
                      {p.code} · {p.label}
                    </option>
                  ))}
                </Select>
              </>
            )}
            <BulkButton onClick={() => setConfirmBulkDelete(true)} disabled={bulk.isPending} danger>
              <Trash2 className="h-3.5 w-3.5" /> Delete
            </BulkButton>
            <button
              type="button"
              onClick={() => setSelected(new Set())}
              className="ml-1 flex h-7 w-7 items-center justify-center rounded-full text-paper/70 hover:bg-paper/15 hover:text-paper"
              aria-label="Clear selection"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      ) : null}

      <ConfirmDialog
        open={confirmBulkDelete}
        onOpenChange={setConfirmBulkDelete}
        title={`Delete ${selected.size} task${selected.size === 1 ? "" : "s"}?`}
        description="This permanently removes the selected tasks along with their subtasks, attachments and history. Archive them instead if you might want them back."
        confirmLabel="Delete permanently"
        loading={bulk.isPending}
        onConfirm={() => {
          runBulk("delete");
          setConfirmBulkDelete(false);
        }}
      />
    </div>
  );
}

function BulkButton({
  children,
  onClick,
  disabled,
  danger,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-[12px] font-medium transition-colors disabled:opacity-50",
        danger ? "text-[#FFB4A3] hover:bg-danger/25" : "text-paper hover:bg-paper/15",
      )}
    >
      {children}
    </button>
  );
}

function useBulkMutation(viewKey: string, onDone: () => void) {
  const [pending, setPending] = React.useState(false);
  const mutate = React.useCallback(
    async (payload: { ids: string[]; action: string; [key: string]: unknown }) => {
      setPending(true);
      try {
        const res = await api.post<{ affected?: number; updated?: number; deleted?: number }>("/tasks/bulk", payload);
        const n = res?.affected ?? res?.updated ?? res?.deleted ?? payload.ids.length;
        const label: Record<string, string> = {
          complete: "completed",
          restore: "restored",
          archive: "archived",
          unarchive: "moved back to open",
          delete: "deleted",
          priority: "re-prioritised",
          due: "rescheduled",
          today: "due today",
          tomorrow: "due tomorrow",
          category: "recategorised",
        };
        toast.success(`${n} task${n === 1 ? "" : "s"} ${label[payload.action] ?? "updated"}.`);
        onDone();
      } catch (err) {
        toast.error(errorMessage(err));
      } finally {
        setPending(false);
      }
      void viewKey;
    },
    [onDone, viewKey],
  );
  return { mutate, isPending: pending };
}

// Re-export so pages can type their data if needed.
export type { TaskListOut };
