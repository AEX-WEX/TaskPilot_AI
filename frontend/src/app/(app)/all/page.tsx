"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.all;

export default function AllTasksPage() {
  return <TaskWorkspace viewKey="all" apiView="all" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
