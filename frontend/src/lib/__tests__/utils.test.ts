// Tests for the display helpers in lib/utils.ts. Dates are built in local time, so they pass in any timezone.

import { describe, expect, it } from "vitest";
import {
  cn,
  formatBytes,
  formatClock,
  formatDue,
  formatMinutes,
  formatDueShort,
  fromDateTimeLocal,
  greetingFor,
  humanizeAction,
  initials,
  parseDate,
  priorityMeta,
  taskSearchText,
  toDateTimeLocal,
  PRIORITIES,
} from "@/lib/utils";
import type { Task } from "@/lib/types";

describe("cn", () => {
  it("merges conditional classes and resolves Tailwind conflicts", () => {
    expect(cn("px-2", false && "hidden", "px-4", undefined)).toBe("px-4");
  });
});

describe("date helpers", () => {
  it("parses valid ISO strings and rejects junk", () => {
    expect(parseDate("2026-03-15T10:00:00Z")).toBeInstanceOf(Date);
    expect(parseDate(null)).toBeNull();
    expect(parseDate("")).toBeNull();
    expect(parseDate("not-a-date")).toBeNull();
  });

  it("formats today, tomorrow, yesterday and other dates", () => {
    // 15:30 local time, a number of days from today.
    const at = (daysFromNow: number) => {
      const d = new Date();
      d.setDate(d.getDate() + daysFromNow);
      d.setHours(15, 30, 0, 0);
      return d.toISOString();
    };
    expect(formatDue(at(0))).toBe("Today, 15:30");
    expect(formatDue(at(1))).toBe("Tomorrow, 15:30");
    expect(formatDue(at(-1))).toBe("Yesterday, 15:30");
    expect(formatDue(at(0), { withTime: false })).toBe("Today");
    expect(formatDue(null)).toBe("No date");
    expect(formatDue("garbage")).toBe("No date");

    // Another year must show the year; the exact day depends on when the test runs.
    const nextYear = new Date();
    nextYear.setFullYear(nextYear.getFullYear() + 1);
    nextYear.setHours(9, 5, 0, 0);
    expect(formatDue(nextYear.toISOString())).toMatch(/^\d{1,2} [A-Z][a-z]{2} \d{4}, 09:05$/);
    expect(formatDue(nextYear.toISOString(), { compact: true })).toMatch(/^\d{1,2} [A-Z][a-z]{2} \d{4}$/);
  });

  it("formats the short and datetime-local variants", () => {
    const local = new Date(2026, 2, 15, 8, 45, 0, 0);
    expect(formatDueShort(local.toISOString())).toBe("15 Mar, 08:45");
    expect(formatDueShort(null)).toBe("—");
    const roundTrip = fromDateTimeLocal("2026-03-15T08:45");
    expect(roundTrip).toBe(local.toISOString());
    expect(toDateTimeLocal(roundTrip)).toBe("2026-03-15T08:45");
    expect(toDateTimeLocal(null)).toBe("");
    expect(fromDateTimeLocal("")).toBeNull();
    expect(fromDateTimeLocal("nonsense")).toBeNull();
  });
});

describe("priority metadata", () => {
  it("exposes the four P0–P3 tiers in order with the semantic palette", () => {
    expect(PRIORITIES.map((p) => p.code)).toEqual(["P0", "P1", "P2", "P3"]);
    expect(PRIORITIES[0].hex).toBe("#D9482B");
    expect(PRIORITIES[2].hex).toBe("#1F4D3F");
  });

  it("clamps out-of-range priorities instead of returning undefined", () => {
    expect(priorityMeta(0).code).toBe("P0");
    expect(priorityMeta(1).code).toBe("P1");
    expect(priorityMeta(2).code).toBe("P2");
    expect(priorityMeta(3).code).toBe("P3");
    expect(priorityMeta(-5).code).toBe("P0");
    expect(priorityMeta(99).code).toBe("P3");
  });
});

describe("formatting helpers", () => {
  it("formats minutes, bytes, clocks and initials", () => {
    expect(formatMinutes(null)).toBe("0m");
    expect(formatMinutes(45)).toBe("45m");
    expect(formatMinutes(60)).toBe("1h");
    expect(formatMinutes(135)).toBe("2h 15m");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
    expect(formatClock(0)).toBe("0:00");
    expect(formatClock(125)).toBe("2:05");
    expect(initials("Ada Lovelace")).toBe("AL");
    expect(initials("grace brewster hopper")).toBe("GB");
    expect(initials("  ")).toBe("");
  });

  it("greets by time of day using the first name", () => {
    expect(greetingFor("Ada Lovelace", new Date(2026, 0, 1, 8, 0))).toBe("Good morning, Ada");
    expect(greetingFor("Ada Lovelace", new Date(2026, 0, 1, 13, 0))).toBe("Good afternoon, Ada");
    expect(greetingFor("Ada Lovelace", new Date(2026, 0, 1, 21, 0))).toBe("Good evening, Ada");
    expect(greetingFor("", new Date(2026, 0, 1, 8, 0))).toBe("Good morning, there");
  });

  it("humanizes activity actions and builds searchable task text", () => {
    expect(humanizeAction("priority_changed")).toBe("Priority Changed");
    const task = {
      title: "Draft the launch post",
      description: "Cover pricing",
      category: { name: "Professional Work" },
      tags: [{ id: "1", name: "Launch" }],
    } as unknown as Task;
    const text = taskSearchText(task);
    expect(text).toBe("draft the launch post cover pricing professional work launch");
  });
});
