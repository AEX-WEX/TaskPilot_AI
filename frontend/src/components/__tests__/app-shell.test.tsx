// Tests what AppShell does when the session is gone: clear the old user's data and go to the login page.

import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { AppShell } from "@/components/app-shell";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/dashboard" }));

afterEach(() => vi.unstubAllGlobals());

it("redirects a signed-out visitor to login without refetching in a loop", async () => {
  const fetchMock = vi.fn(
    async () => new Response(JSON.stringify({ error: { code: "unauthorized", message: "Sign in" } }), { status: 401 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  const qc = new QueryClient();
  // Left over from the previous user; it must be gone after the redirect.
  qc.setQueryData(["tasks"], ["previous user's task"]);
  const ui = () => (
    <QueryClientProvider client={qc}>
      <AppShell>content</AppShell>
    </QueryClientProvider>
  );
  const view = render(ui());

  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/login?next=%2Fdashboard"));
  // Rendering again must not ask the server again. The short waits give a wrong refetch time to show up.
  for (let i = 0; i < 5; i++) {
    view.rerender(ui());
    await new Promise((r) => setTimeout(r, 30));
  }

  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(qc.getQueryData(["tasks"])).toBeUndefined();
  expect(screen.getByText(/Redirecting to sign in/)).toBeInTheDocument();
});
