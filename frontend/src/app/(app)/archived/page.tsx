/**
 * Archived page (/archived): tasks set aside without deleting them.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.archived;

export default function ArchivedPage() {
  return <TaskWorkspace viewKey="archived" apiView="archived" title={meta.title} description={meta.description} />;
}
