"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.finished;

export default function FinishedPage() {
  return <TaskWorkspace viewKey="finished" apiView="finished" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
