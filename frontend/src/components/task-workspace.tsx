"use client";

/**
 * The task list page. Inbox, Today, Upcoming, High Priority, All, Finished, Archived and the category pages all use it,
 * each with its own `apiView`. It has search, filters, sorting, three view modes (list, board, calendar),
 * drag-and-drop order and bulk actions. The server does the filtering and sorting.
 */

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
  Sparkles,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { attachTasks } from "@/lib/chat";
import { useCategories, useRefreshTasks, useTasks } from "@/lib/hooks";
import { useTrashedToast } from "@/lib/trash";
import type { Task, TaskListOut } from "@/lib/types";
import { useSelection } from "@/lib/use-selection";
import { cn, PRIORITIES } from "@/lib/utils";
import { Button, EmptyState, ErrorState, Input, Segmented, Select, Skeleton } from "@/components/ui";
import { ConfirmDialog } from "@/components/ui/overlays";
import { PageHeader } from "@/components/page-header";
import { BULK_SELECT_CLASS, BulkBar, BulkButton, SelectAllBar } from "@/components/selection";
import { SortableTaskRow, TaskRow } from "@/components/task-row";
import { MonthCalendar } from "@/components/month-calendar";
import { useUI, type ViewMode } from "@/stores/ui";

// The order the backend uses for each view when no sort is chosen. Needed here to know if the list is in manual order.
const DEFAULT_SORT: Record<string, string> = {
  today: "due",
  upcoming: "due",
  high_priority: "priority",
  finished: "completed",
  archived: "manual",
};

// Text for a view without tasks, by `viewKey`. Unknown keys use the text of "all".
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
  title: React.ReactNode;
  description: React.ReactNode;
  /** When set, the list is locked to a single category slug. */
  categorySlug?: string;
  /** Optional extra filter for the backend (e.g. status=active for a category view). */
  status?: string;
  defaultMode?: ViewMode;
  hideViewSwitch?: boolean;
}

/** The whole page content for one task view. */
export function TaskWorkspace({
  viewKey,
  apiView,
  title,
  description,
  categorySlug,
  status,
  defaultMode = "list",
  hideViewSwitch = false,
}: TaskWorkspaceProps) {
  // `searchInput` is the text as typed. `search` follows it a moment later and is what goes to the server.
  const [searchInput, setSearchInput] = React.useState("");
  const [search, setSearch] = React.useState("");
  const [priorities, setPriorities] = React.useState<number[]>([]);
  const [sort, setSort] = React.useState("");
  const [category, setCategory] = React.useState("");
  const [confirmBulkDelete, setConfirmBulkDelete] = React.useState(false);
  // Task ids in the order the user just dropped them, shown until the server's list arrives. null = use the server's order.
  const [localOrder, setLocalOrder] = React.useState<string[] | null>(null);

  // The chosen view mode is remembered per view, for as long as the app stays open.
  const storedMode = useUI((s) => s.viewModes[viewKey]);
  const setViewMode = useUI((s) => s.setViewMode);
  const setQuickAddOpen = useUI((s) => s.setQuickAddOpen);
  const openTask = useUI((s) => s.openTask);
  const mode: ViewMode = storedMode ?? defaultMode;

  const categories = useCategories();
  const refresh = useRefreshTasks();

  // Wait 220 ms after the last key before searching.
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
    // The highest limit the API allows.
    limit: 500,
  });

  const items = query.data?.items ?? [];
  const effectiveSort = sort || DEFAULT_SORT[apiView] || "manual";
  // Dragging only makes sense when the list shows the user's own order.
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
    // Tasks that are not in the local order go to the end.
    return [...items].sort((a, b) => (idx.get(a.id) ?? 1e9) - (idx.get(b.id) ?? 1e9));
  }, [items, localOrder]);

  // Board columns group by priority, so ranges must follow that order there.
  const selection = useSelection(
    (mode === "board" ? [...ordered].sort((a, b) => a.priority - b.priority) : mode === "calendar" ? [] : ordered).map((t) => t.id),
  );

  // The pointer must move 6 px before a drag starts, so a normal click still works. The keyboard can reorder too.
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const isFinished = apiView === "finished";
  const isArchived = apiView === "archived";

  /** Saves the new order. The list changes at once and goes back if the request fails. */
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

  // After a bulk action: drop the selection and load the tasks again.
  const bulk = useBulkMutation(viewKey, () => {
    selection.clear();
    setLocalOrder(null);
    refresh();
  });

  /** Runs one action on all selected tasks. `extra` carries values such as the new priority. */
  function runBulk(action: string, extra: Record<string, unknown> = {}) {
    const ids = selection.ids;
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
        title={title}
        description={description}
        actions={
          <Button variant="outline" size="sm" onClick={() => setQuickAddOpen(true, "task")}>
            <Plus className="h-3.5 w-3.5" /> New task
          </Button>
        }
      />

      {/* Toolbar */}
      <div className="@container mb-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[150px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <Input
              data-page-search
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Filter tasks…"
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
              className="h-9 w-[132px]"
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
            className="h-9 w-[132px]"
          >
            <option value="">Default order</option>
            <option value="manual">Manual (drag to reorder)</option>
            <option value="priority">Priority</option>
            <option value="due">Due date</option>
            <option value="created">Newest first</option>
            <option value="title">Title A–Z</option>
            <option value="completed">Recently completed</option>
          </Select>

          <div className="flex items-center gap-1" role="group" aria-label="Filter by priority">
            {PRIORITIES.map((p, i) => {
              const active = priorities.includes(i);
              return (
                <button
                  key={p.code}
                  type="button"
                  aria-pressed={active}
                  title={`Show ${p.label.toLowerCase()} priority`}
                  onClick={() => setPriorities((prev) => (prev.includes(i) ? prev.filter((x) => x !== i) : [...prev, i]))}
                  className={cn(
                    "mono h-8 rounded-full border px-2 text-[11px] font-medium transition-colors",
                    active ? p.bg + " ring-2 ring-orange/25" : "border-line bg-surface text-muted hover:border-line-strong hover:text-ink",
                  )}
                >
                  {p.code}
                </button>
              );
            })}
          </div>

          {!hideViewSwitch ? (
            <Segmented<ViewMode>
              value={mode}
              onChange={(v) => setViewMode(viewKey, v)}
              ariaLabel="Switch view"
              options={[
                { value: "list", label: <><List className="h-3.5 w-3.5" /> <span className="sr-only @min-[900px]:not-sr-only">List</span></>, title: "List view" },
                { value: "board", label: <><Columns3 className="h-3.5 w-3.5" /> <span className="sr-only @min-[900px]:not-sr-only">Board</span></>, title: "Board view by priority" },
                { value: "calendar", label: <><CalendarDays className="h-3.5 w-3.5" /> <span className="sr-only @min-[900px]:not-sr-only">Calendar</span></>, title: "Calendar view" },
              ]}
            />
          ) : null}

          {hasFilters ? (
            <button type="button" onClick={clearFilters} className="text-[12px] font-medium text-orange hover:underline">
              Clear filters
            </button>
          ) : null}
        </div>
      </div>

      {ordered.length > 0 && mode !== "calendar" && !query.isError ? (
        <SelectAllBar selection={selection} shown={ordered.length} total={total} noun="task" />
      ) : null}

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
                      <TaskRow key={t.id} task={t} dense selected={selection.selected.has(t.id)} onToggleSelect={selection.toggle} />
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
            <div className="space-y-1">
              {ordered.map((t) =>
                canReorder ? (
                  <SortableTaskRow
                    key={t.id}
                    id={t.id}
                    task={t}
                    selected={selection.selected.has(t.id)}
                    onToggleSelect={selection.toggle}
                  />
                ) : (
                  <TaskRow key={t.id} task={t} selected={selection.selected.has(t.id)} onToggleSelect={selection.toggle} />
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
      <BulkBar selection={selection}>
            {isFinished || isArchived ? (
              <>
                <BulkButton icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={() => runBulk(isArchived ? "unarchive" : "restore")} disabled={bulk.isPending}>Restore</BulkButton>
                {isArchived ? (
                  <BulkButton icon={<ArchiveRestore className="h-3.5 w-3.5" />} onClick={() => runBulk("restore")} disabled={bulk.isPending}>Move to open</BulkButton>
                ) : null}
              </>
            ) : (
              <>
                <BulkButton icon={<Sparkles className="h-3.5 w-3.5" />} onClick={() => attachTasks(ordered.filter((t) => selection.selected.has(t.id)))}>Ask AI</BulkButton>
                <BulkButton icon={<CheckCircle2 className="h-3.5 w-3.5" />} onClick={() => runBulk("complete")} disabled={bulk.isPending}>Complete</BulkButton>
                <BulkButton icon={<Archive className="h-3.5 w-3.5" />} onClick={() => runBulk("archive")} disabled={bulk.isPending}>Archive</BulkButton>
                <Select
                  value=""
                  aria-label="Set due date for selected tasks"
                  disabled={bulk.isPending}
                  onChange={(e) => (e.target.value ? runBulk(e.target.value) : undefined)}
                  className={BULK_SELECT_CLASS}
                >
                  <option value="" className="text-ink">Due…</option>
                  <option value="today" className="text-ink">Today</option>
                  <option value="tomorrow" className="text-ink">Tomorrow</option>
                </Select>
                <Select
                  value=""
                  aria-label="Set priority for selected tasks"
                  disabled={bulk.isPending}
                  onChange={(e) => {
                    if (e.target.value === "") return;
                    runBulk("priority", { priority: Number(e.target.value) });
                  }}
                  className={BULK_SELECT_CLASS}
                >
                  <option value="" className="text-ink">Priority…</option>
                  {PRIORITIES.map((p, i) => (
                    <option key={p.code} value={i} className="text-ink">
                      {p.code} · {p.label}
                    </option>
                  ))}
                </Select>
              </>
            )}
            <BulkButton icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirmBulkDelete(true)} disabled={bulk.isPending} danger>Delete</BulkButton>
      </BulkBar>

      <ConfirmDialog
        open={confirmBulkDelete}
        onOpenChange={setConfirmBulkDelete}
        title={`Move ${selection.count} task${selection.count === 1 ? "" : "s"} to Trash?`}
        description="Their subtasks and attachments go with them. You can restore everything from Trash for 30 days."
        confirmLabel="Move to Trash"
        loading={bulk.isPending}
        onConfirm={() => {
          runBulk("delete");
          setConfirmBulkDelete(false);
        }}
      />
    </div>
  );
}

/** Sends a bulk action to the API and shows the result. Deleting goes to the trash and offers "Undo". */
function useBulkMutation(viewKey: string, onDone: () => void) {
  const [pending, setPending] = React.useState(false);
  const trashed = useTrashedToast();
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
          priority: "re-prioritised",
          due: "rescheduled",
          today: "due today",
          tomorrow: "due tomorrow",
          category: "recategorised",
        };
        if (payload.action === "delete") trashed(`${n} task${n === 1 ? "" : "s"} moved to Trash.`, { task_ids: payload.ids });
        else toast.success(`${n} task${n === 1 ? "" : "s"} ${label[payload.action] ?? "updated"}.`);
        onDone();
      } catch (err) {
        toast.error(errorMessage(err));
      } finally {
        setPending(false);
      }
      void viewKey;
    },
    [onDone, trashed, viewKey],
  );
  return { mutate, isPending: pending };
}

// Re-export so pages can type their data if needed.
export type { TaskListOut };
