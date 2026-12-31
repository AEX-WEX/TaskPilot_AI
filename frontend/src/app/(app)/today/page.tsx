/**
 * Today page (/today): open tasks due before midnight, and everything already overdue.
 * The API decides what "today" means from the timezone saved on the account.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.today;

export default function TodayPage() {
  return <TaskWorkspace viewKey="today" apiView="today" title={meta.title} description={meta.description} />;
}
