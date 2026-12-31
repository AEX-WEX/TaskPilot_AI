/**
 * Finished page (/finished): completed tasks, which can be restored from here.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.finished;

export default function FinishedPage() {
  return <TaskWorkspace viewKey="finished" apiView="finished" title={meta.title} description={meta.description} />;
}
