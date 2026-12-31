// Tests the month calendar: tasks on the right day, order, overflow, undated tasks and moving between months.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { MonthCalendar } from "@/components/month-calendar";
import { makeTask } from "@/test/fixtures";

// A set month, so the tests do not depend on today's date.
const MARCH = new Date(2026, 2, 1, 12, 0, 0);

/** Due date in local time, as the calendar groups by local day. Months count from 0. */
function dueOn(year: number, monthIndex: number, day: number, hour = 10): string {
  return new Date(year, monthIndex, day, hour, 0, 0).toISOString();
}

describe("MonthCalendar", () => {
  it("renders the month grid and places tasks on their due dates", () => {
    const tasks = [
      makeTask({ id: "a", title: "Draft the launch post", due_at: dueOn(2026, 2, 14), priority: 1 }),
      makeTask({ id: "b", title: "Pay the invoice", due_at: dueOn(2026, 2, 14), priority: 0 }),
      makeTask({ id: "c", title: "Call the dentist", due_at: dueOn(2026, 2, 20), priority: 3, status: "completed" }),
    ];
    render(<MonthCalendar tasks={tasks} initialMonth={MARCH} />);

    expect(screen.getByRole("heading", { name: "March 2026" })).toBeInTheDocument();
    expect(screen.getByText("3 scheduled")).toBeInTheDocument();
    // Priority ordering inside the day: P0 before P1.
    const dayButtons = screen.getAllByRole("button", { name: /Draft the launch post|Pay the invoice/ });
    expect(dayButtons.map((b) => b.getAttribute("title"))).toEqual([
      "P0 · Pay the invoice",
      "P1 · Draft the launch post",
    ]);
    expect(screen.getByTitle("P3 · Call the dentist")).toBeInTheDocument();
    expect(screen.queryByText(/have no due date/)).not.toBeInTheDocument();
  });

  it("collapses busy days to three tasks and reports the overflow", () => {
    const tasks = ["One", "Two", "Three", "Four", "Five"].map((title, i) =>
      makeTask({ id: `t${i}`, title, due_at: dueOn(2026, 2, 10), priority: i }),
    );
    render(<MonthCalendar tasks={tasks} initialMonth={MARCH} />);
    expect(screen.getByText("+2")).toBeInTheDocument();
    // Sorted by priority (P0 first): One, Two, Three are visible; Four and Five collapse into +2.
    expect(screen.getByText("Three")).toBeInTheDocument();
    expect(screen.queryByText("Four")).not.toBeInTheDocument();
    expect(screen.queryByText("Five")).not.toBeInTheDocument();
  });

  it("notes undated tasks and calls onOpenTask when a task is clicked", async () => {
    const onOpenTask = vi.fn();
    const tasks = [
      makeTask({ id: "dated", title: "Ship the report", due_at: dueOn(2026, 2, 5) }),
      makeTask({ id: "u1", title: "Someday idea" }),
      makeTask({ id: "u2", title: "Another someday idea" }),
    ];
    render(<MonthCalendar tasks={tasks} initialMonth={MARCH} onOpenTask={onOpenTask} />);
    expect(screen.getByText(/2 tasks in this view have no due date/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Ship the report" }));
    expect(onOpenTask).toHaveBeenCalledWith("dated");
  });

  it("navigates between months and returns to the current month", async () => {
    const tasks = [makeTask({ id: "dated", title: "April planning", due_at: dueOn(2026, 3, 20) })];
    render(<MonthCalendar tasks={tasks} initialMonth={MARCH} />);

    await userEvent.click(screen.getByRole("button", { name: "Next month" }));
    expect(screen.getByRole("heading", { name: "April 2026" })).toBeInTheDocument();
    expect(screen.getByTitle("P2 · April planning")).toBeInTheDocument();
    expect(screen.getByText("1 scheduled")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Previous month" }));
    expect(screen.getByRole("heading", { name: "March 2026" })).toBeInTheDocument();
    expect(screen.queryByTitle("P2 · April planning")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next month" }));
    await userEvent.click(screen.getByRole("button", { name: "Today" }));
    const now = new Date();
    const monthName = now.toLocaleString("en-US", { month: "long" });
    expect(screen.getByRole("heading", { name: `${monthName} ${now.getFullYear()}` })).toBeInTheDocument();
  });
});
