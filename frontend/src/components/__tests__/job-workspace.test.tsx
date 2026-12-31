// Tests the jobs page: documents inside an application, and the default resume and cover letter in the add form.

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import JobsPage from "@/app/(app)/jobs/page";

afterEach(() => vi.unstubAllGlobals());

it("opens the document library from an application on the pipeline board", async () => {
  const job = {
    id: "job-one", role: "Product engineer", company: "Acme", stage: "to_apply",
    position: 0, events: [], created_at: "2026-01-01T12:00:00Z", updated_at: "2026-01-01T12:00:00Z",
  };
  const file = { id: "letter-one", kind: "cover_letter", filename: "Acme letter.pdf", created_at: job.created_at, size_bytes: 1500 };
  // Fake server: answers by path; anything else gets an empty list.
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const path = new URL(url, "http://localhost").pathname;
    let data: unknown = [];
    if (path.endsWith("/jobs")) data = { items: [job], total: 1, stage_counts: {} };
    if (path.endsWith("/jobs/job-one")) data = job;
    if (path.endsWith("/jobs/job-one/attachments")) data = [file];
    return new Response(JSON.stringify(data));
  }));
  const user = userEvent.setup();
  render(<QueryClientProvider client={new QueryClient()}><JobsPage /></QueryClientProvider>);
  await user.click(await screen.findByRole("button", { name: /Acme.*Product engineer/i }));
  const workspace = await screen.findByRole("navigation", { name: "Application workspace" });
  await user.click(within(workspace).getByRole("button", { name: "Documents" }));
  const download = await screen.findByRole("link", { name: "Download Acme letter.pdf" });
  expect(download.getAttribute("href")).toMatch(/\/tasks\/attachments\/letter-one\/download$/);
  expect(screen.getByRole("heading", { name: /Cover letters/ })).toBeVisible();
});

it("offers uploads on the empty board and preselects both defaults when adding a role", async () => {
  const library = {
    items: [
      { id: "r", kind: "library_resume", filename: "Engineer.docx" },
      { id: "c", kind: "library_cover_letter", filename: "Introduction.pdf" },
    ],
    defaults: { resume: "r", cover_letter: "c" },
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const path = new URL(url, "http://localhost").pathname;
    return new Response(JSON.stringify(path.endsWith("/jobs/documents") ? library :
      path.endsWith("/jobs") ? { items: [], total: 0, stage_counts: {} } : []));
  }));
  const user = userEvent.setup();
  render(<QueryClientProvider client={new QueryClient()}><JobsPage /></QueryClientProvider>);
  expect(screen.getByLabelText("Upload Cover letter")).toBeInTheDocument();
  expect(screen.getByLabelText("Upload Resume")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: /add your first application/i }));
  const form = within(screen.getByRole("dialog"));
  expect(form.getByRole("combobox", { name: "Resume" })).toHaveValue("r");
  const cover = form.getByRole("combobox", { name: "Cover letter" });
  expect(cover).toHaveValue("c");
  // The default is only a suggestion; the user can choose no letter.
  await user.selectOptions(cover, "");
  expect(cover).toHaveValue("");
});
