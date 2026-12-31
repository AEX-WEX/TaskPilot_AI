/**
 * Inbox page (/inbox): open tasks that have no due date yet.
 * The list, search, bulk actions and view modes all live in TaskWorkspace; this page only picks the view.
 */
"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.inbox;

export default function InboxPage() {
  return <TaskWorkspace viewKey="inbox" apiView="inbox" title={meta.title} description={meta.description} />;
}
