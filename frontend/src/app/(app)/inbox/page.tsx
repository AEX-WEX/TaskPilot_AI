"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.inbox;

export default function InboxPage() {
  return <TaskWorkspace viewKey="inbox" apiView="inbox" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
