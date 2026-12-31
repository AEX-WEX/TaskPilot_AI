/**
 * High Priority page (/high-priority): open tasks rated P0 or P1.
 * Note the two spellings: the route and saved view use a dash, the API uses an underscore.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META["high-priority"];

export default function HighPriorityPage() {
  return <TaskWorkspace viewKey="high-priority" apiView="high_priority" title={meta.title} description={meta.description} />;
}
