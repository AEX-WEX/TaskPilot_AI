/**
 * All Tasks page (/all): every open task, in all categories. Finished and archived tasks are not in it.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.all;

export default function AllTasksPage() {
  return <TaskWorkspace viewKey="all" apiView="all" title={meta.title} description={meta.description} />;
}
