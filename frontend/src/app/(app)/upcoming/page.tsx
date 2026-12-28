"use client";

import { TaskWorkspace } from "@/components/task-workspace";
import { TASK_VIEW_META } from "@/lib/constants";

const meta = TASK_VIEW_META.upcoming;

export default function UpcomingPage() {
  return <TaskWorkspace viewKey="upcoming" apiView="upcoming" eyebrow={meta.eyebrow} title={meta.title} description={meta.description} />;
}
