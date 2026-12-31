/**
 * Upcoming page (/upcoming): open tasks due tomorrow or later.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.upcoming;

export default function UpcomingPage() {
  return <TaskWorkspace viewKey="upcoming" apiView="upcoming" title={meta.title} description={meta.description} />;
}
