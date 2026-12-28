"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.today;

export default function TodayPage() {
  return <TaskWorkspace viewKey="today" apiView="today" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
