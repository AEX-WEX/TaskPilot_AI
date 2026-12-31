"use client";

/**
 * Trash: deleted tasks and job applications can be restored until they expire.
 * Used by the trash page and by the task and job screens, which offer Undo after a delete.
 */
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { useRefreshTasks } from "@/lib/hooks";

/** One row on the trash page. After `expires_at` the item is deleted for good. */
export interface TrashItem {
  kind: "task" | "job";
  id: string;
  title: string;
  subtitle: string | null;
  deleted_at: string;
  expires_at: string;
}

export interface TrashIds {
  task_ids?: string[];
  job_ids?: string[];
}

export function useTrash() {
  return useQuery<{ items: TrashItem[]; total: number; retention_days: number }>({
    queryKey: ["trash"],
    queryFn: () => api.get("/trash"),
  });
}

/** Returns a function that says something moved to the trash and offers to undo it for ten seconds. */
export function useTrashedToast() {
  const refresh = useRefreshTasks();
  return (message: string, ids: TrashIds) =>
    toast.success(message, {
      duration: 10_000,
      action: {
        label: "Undo",
        onClick: () => {
          api
            .post<{ restored: number }>("/trash/restore", ids)
            .then(() => {
              refresh();
              toast.success("Restored.");
            })
            .catch((err) => toast.error(errorMessage(err)));
        },
      },
    });
}
