/**
 * Trash page (/trash): deleted tasks and job applications, which can be restored or deleted for good.
 * The server removes items by itself when the retention time is over. Subtasks are not listed separately
 * when their parent is in the trash too.
 */
"use client";

import * as React from "react";
import { BriefcaseBusiness, ListTodo, RotateCcw, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useRefreshTasks } from "@/lib/hooks";
import { useTrash, type TrashIds, type TrashItem } from "@/lib/trash";
import { useSelection } from "@/lib/use-selection";
import { cn, relativeTime } from "@/lib/utils";
import { Button, EmptyState, ErrorState, Skeleton } from "@/components/ui";
import { ConfirmDialog } from "@/components/ui/overlays";
import { PageHeader } from "@/components/page-header";
import { BulkBar, BulkButton, SelectAllBar, SelectBox } from "@/components/selection";

// One shared empty array, so the list keeps the same identity while the data is loading.
const NO_ITEMS: TrashItem[] = [];

/** Text for the time left before an item is removed. Rounds up, so the last day never shows as 0. */
function daysLeft(expiresAt: string): string {
  const days = Math.max(0, Math.ceil((new Date(expiresAt).getTime() - Date.now()) / 86_400_000));
  return days <= 1 ? "Deleted within a day" : `${days} days left`;
}

export default function TrashPage() {
  const trash = useTrash();
  const refresh = useRefreshTasks();
  const items = trash.data?.items ?? NO_ITEMS;
  const selection = useSelection(items.map((i) => i.id));
  // Which "delete forever" question is open: for the ticked items, for the whole trash, or none.
  const [confirm, setConfirm] = React.useState<"selected" | "all" | null>(null);
  const [busy, setBusy] = React.useState(false);

  /** Splits selected ids into tasks and jobs, because the API takes them as two lists. */
  function idsOf(ids: string[]): TrashIds {
    const chosen = items.filter((i) => ids.includes(i.id));
    return {
      task_ids: chosen.filter((i) => i.kind === "task").map((i) => i.id),
      job_ids: chosen.filter((i) => i.kind === "job").map((i) => i.id),
    };
  }

  /** Runs a restore or delete, and shows the text it returns as a toast. Lists are refreshed even after an error. */
  async function run(action: () => Promise<string>) {
    setBusy(true);
    try {
      toast.success(await action());
      selection.clear();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      refresh();
      setBusy(false);
      setConfirm(null);
    }
  }

  const count = (n: number) => `${n} item${n === 1 ? "" : "s"}`;

  const restore = (ids: string[]) =>
    run(async () => `${count((await api.post<{ restored: number }>("/trash/restore", idsOf(ids))).restored)} restored.`);

  // Permanent delete. Which request is sent depends on the question the user just confirmed.
  const purge = () =>
    run(async () => {
      const res =
        confirm === "all"
          ? await api.del<{ deleted: number }>("/trash")
          : await api.post<{ deleted: number }>("/trash/purge", idsOf(selection.ids));
      return `${count(res.deleted)} permanently deleted.`;
    });

  return (
    <div>
      <PageHeader
        eyebrow="Recently deleted"
        title="Trash"
        description={`Deleted tasks and job applications stay here for ${trash.data?.retention_days ?? 30} days, then they're removed for good.`}
        actions={
          items.length ? (
            <Button variant="outline" size="sm" onClick={() => setConfirm("all")} disabled={busy}>
              <Trash2 className="h-3.5 w-3.5" /> Empty trash
            </Button>
          ) : null
        }
      />

      {trash.isLoading ? (
        <div className="space-y-2" aria-busy="true" aria-label="Loading trash">
          {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-14 rounded-xl" />)}
        </div>
      ) : trash.isError ? (
        <ErrorState message={errorMessage(trash.error)} onRetry={() => void trash.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState icon={<Trash2 className="h-5 w-5" />} title="Trash is empty" description="Anything you delete will wait here in case you want it back." />
      ) : (
        <>
          {/* Trashed items, newest first */}
          <SelectAllBar selection={selection} shown={items.length} noun="item" />
          <ul className="space-y-1.5">
            {items.map((item) => {
              const selected = selection.selected.has(item.id);
              const Icon = item.kind === "job" ? BriefcaseBusiness : ListTodo;
              return (
                <li
                  key={item.id}
                  className={cn("flex items-center gap-2.5 rounded-xl border bg-surface px-2.5 py-2.5", selected ? "border-orange/60 bg-orange-soft/40" : "border-line")}
                >
                  <SelectBox checked={selected} label={`Select ${item.title}`} onToggle={(shift) => selection.toggle(item.id, shift)} />
                  <Icon className="h-4 w-4 shrink-0 text-muted" aria-label={item.kind === "job" ? "Job application" : "Task"} />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[14px] font-medium text-ink">{item.title}</p>
                    <p className="truncate text-[12px] text-muted">
                      {item.subtitle ? `${item.subtitle} · ` : ""}Deleted {relativeTime(item.deleted_at)} · {daysLeft(item.expires_at)}
                    </p>
                  </div>
                  <Button variant="ghost" size="sm" disabled={busy} onClick={() => void restore([item.id])} aria-label={`Restore ${item.title}`}>
                    <RotateCcw className="h-3.5 w-3.5" /> Restore
                  </Button>
                </li>
              );
            })}
          </ul>
        </>
      )}

      {/* Actions for the ticked items */}
      <BulkBar selection={selection}>
        <BulkButton icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={() => void restore(selection.ids)} disabled={busy}>Restore</BulkButton>
        <BulkButton icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirm("selected")} disabled={busy} danger>Delete forever</BulkButton>
      </BulkBar>

      {/* Shared question for both kinds of permanent delete */}
      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(open) => (open ? undefined : setConfirm(null))}
        title={confirm === "all" ? "Empty the trash?" : `Delete ${count(selection.count)} forever?`}
        description="This also removes their subtasks and attached files. You can't undo it."
        confirmLabel={confirm === "all" ? "Empty trash" : "Delete forever"}
        loading={busy}
        onConfirm={() => void purge()}
      />
    </div>
  );
}
