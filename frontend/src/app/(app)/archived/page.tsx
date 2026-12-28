"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.archived;

export default function ArchivedPage() {
  return <TaskWorkspace viewKey="archived" apiView="archived" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
