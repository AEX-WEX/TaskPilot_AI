"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META["high-priority"];

export default function HighPriorityPage() {
  return <TaskWorkspace viewKey="high-priority" apiView="high_priority" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
