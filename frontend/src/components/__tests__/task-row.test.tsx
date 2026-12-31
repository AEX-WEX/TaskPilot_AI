// Tests one row in a task list: what it shows for each kind of task, and what its buttons do.
// Task actions are mocked, so nothing is sent to a server.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as Tooltip from "@radix-ui/react-tooltip";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TaskRow } from "@/components/task-row";
import { doneMessage } from "@/lib/utils";
import { useUI } from "@/stores/ui";
import { makeTask } from "@/test/fixtures";

// Records every useTaskAction call. The row creates its actions in a set order, so tests find them by position.
const mocks = vi.hoisted(() => {
  const calls: { mutate: ReturnType<typeof vi.fn>; mutateAsync: ReturnType<typeof vi.fn>; options: Record<string, unknown> }[] = [];
  return {
    calls,
    useTaskAction: (_fn: unknown, options: Record<string, unknown> = {}) => {
      const mutate = vi.fn();
      const mutateAsync = vi.fn().mockResolvedValue(undefined);
      calls.push({ mutate, mutateAsync, options });
      return { mutate, mutateAsync, isPending: false };
    },
  };
});

vi.mock("@/lib/hooks", () => ({
  useTaskAction: (fn: unknown, options?: Record<string, unknown>) => mocks.useTaskAction(fn, options),
}));

vi.mock("@/lib/trash", () => ({ useTrashedToast: () => vi.fn() }));

/** Rows use tooltips, which need this provider. */
function renderRow(ui: React.ReactElement) {
  return render(<Tooltip.Provider delayDuration={0}>{ui}</Tooltip.Provider>);
}

beforeEach(() => {
  // Empty the same array instead of replacing it: the mock above keeps pushing to it.
  mocks.calls.length = 0;
  useUI.setState({ selectedTaskId: null });
});

describe("TaskRow", () => {
  it("shows the repeat and streak, and hides a streak of zero", () => {
    const task = makeTask({ recurrence: { freq: "daily", interval: 1 }, streak: { current: 4, best: 9 } });
    const { unmount } = renderRow(<TaskRow task={task} />);
    expect(screen.getByText("Every day")).toBeInTheDocument();
    expect(screen.getByLabelText("Streak 4")).toHaveTextContent("4");
    unmount();
    renderRow(<TaskRow task={{ ...task, streak: { current: 0, best: 9 } }} />);
    expect(screen.queryByLabelText(/Streak/)).toBeNull();
    expect(doneMessage({ streak: { current: 4, best: 9 } })).toBe("Done. 4 in a row.");
    expect(doneMessage({ streak: null })).toBe("Task completed.");
  });

  it("shows where the link goes and opens it without opening the task", async () => {
    renderRow(<TaskRow task={makeTask({ link: "https://www.example.com/apply?id=1" })} />);
    const link = screen.getByRole("link", { name: "example.com" });
    expect(link).toHaveAttribute("href", "https://www.example.com/apply?id=1");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    await userEvent.click(link);
    expect(useUI.getState().selectedTaskId).toBeNull();
  });

  it("renders title, priority, category, tags, due state and AI provenance", () => {
    const task = makeTask({
      id: "task-42",
      title: "Draft the launch post",
      description: "Cover pricing and availability",
      priority: 0,
      priority_source: "ai",
      ai_meta: { used_ai: true },
      source: "nl",
      due_at: new Date(Date.now() - 3600_000).toISOString(),
      is_overdue: true,
      tags: [
        { id: "1", name: "launch" },
        { id: "2", name: "writing" },
        { id: "3", name: "q3" },
        { id: "4", name: "urgent-ish" },
      ],
      subtask_counts: { done: 1, total: 3 },
      blocked: true,
      job_application: { id: "job-1", company: "Acme Robotics", role: "AI Engineer", stage: "applied" },
    });
    renderRow(<TaskRow task={task} />);

    expect(screen.getByText("Draft the launch post")).toBeInTheDocument();
    expect(screen.getByText("Cover pricing and availability")).toBeInTheDocument();
    expect(screen.getByText("P0")).toBeInTheDocument();
    expect(screen.getByText("Professional Work")).toBeInTheDocument();
    expect(screen.getByText("Overdue ·", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("#launch")).toBeInTheDocument();
    expect(screen.getByText("#q3")).toBeInTheDocument();
    // Only three tags are shown; the rest become "+1".
    expect(screen.queryByText("#urgent-ish")).not.toBeInTheDocument();
    expect(screen.getByText("+1")).toBeInTheDocument();
    expect(screen.getByText("1/3")).toBeInTheDocument();
    expect(screen.getByText("Blocked")).toBeInTheDocument();
    expect(screen.getByText("Acme Robotics")).toBeInTheDocument();
    expect(screen.getByText("AI suggested")).toBeInTheDocument();
    expect(screen.queryByText("You set this")).not.toBeInTheDocument();
    expect(screen.getByTestId("task-row")).toHaveAttribute("data-task-id", "task-42");
  });

  it("labels manual overrides as user-set and hides the category when asked", () => {
    const task = makeTask({ priority: 1, priority_override: true, priority_source: "user" });
    renderRow(<TaskRow task={task} showCategory={false} />);
    expect(screen.getByText("You set this")).toBeInTheDocument();
    expect(screen.queryByText("AI suggested")).not.toBeInTheDocument();
    expect(screen.queryByText("Professional Work")).not.toBeInTheDocument();
    expect(screen.getByText("P1")).toBeInTheDocument();
  });

  it("shows suggested due dates for undated urgent tasks", () => {
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    tomorrow.setHours(17, 0, 0, 0);
    const task = makeTask({ suggested_due_at: tomorrow.toISOString(), suggested_due_reason: "High priority without a date" });
    renderRow(<TaskRow task={task} />);
    expect(screen.getByText(/Suggested Tomorrow/)).toBeInTheDocument();
  });

  it("opens the detail sheet from the row and selects via the checkbox", async () => {
    const onToggleSelect = vi.fn();
    renderRow(<TaskRow task={makeTask({ id: "task-open" })} onToggleSelect={onToggleSelect} />);

    await userEvent.click(screen.getByTestId("task-row"));
    expect(useUI.getState().selectedTaskId).toBe("task-open");

    const checkbox = screen.getByRole("checkbox", { name: "Select Draft the launch post" });
    expect(checkbox).toHaveAttribute("aria-checked", "false");
    await userEvent.click(checkbox);
    expect(onToggleSelect).toHaveBeenCalledWith("task-open", false);
    // Ticking the checkbox must not open another task or close this one.
    expect(useUI.getState().selectedTaskId).toBe("task-open");
  });

  it("completes an active task and restores finished or archived ones", async () => {
    const { rerender } = renderRow(<TaskRow task={makeTask({ title: "Active task" })} />);
    await userEvent.click(screen.getByRole("button", { name: "Complete Active task" }));
    // Calls are registered in order: complete, restore, archive, unarchive, duplicate, remove.
    expect(mocks.calls[0].mutate).toHaveBeenCalledTimes(1);
    expect(mocks.calls[1].mutate).not.toHaveBeenCalled();

    mocks.calls.length = 0;
    rerender(
      <Tooltip.Provider delayDuration={0}>
        <TaskRow task={makeTask({ title: "Done task", status: "completed" })} />
      </Tooltip.Provider>,
    );
    const doneTitle = screen.getByText("Done task");
    expect(doneTitle.className).toContain("line-through");
    await userEvent.click(screen.getByRole("button", { name: "Restore Done task" }));
    expect(mocks.calls[1].mutate).toHaveBeenCalledTimes(1);
    expect(mocks.calls[0].mutate).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Restore task" })).toBeInTheDocument();

    mocks.calls.length = 0;
    rerender(
      <Tooltip.Provider delayDuration={0}>
        <TaskRow task={makeTask({ title: "Archived task", status: "archived" })} />
      </Tooltip.Provider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Restore Archived task" }));
    expect(mocks.calls[1].mutate).toHaveBeenCalledTimes(1);
  });

  it("can hide selection controls and drag handles are exposed when provided", () => {
    renderRow(<TaskRow task={makeTask()} selectable={false} dragHandleProps={{ "aria-label": "Reorder task" }} />);
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reorder task" })).toBeInTheDocument();
  });
});
