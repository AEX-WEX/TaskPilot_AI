/**
 * Tests for the login page: signing in, creating an account, error messages and the redirect to the dashboard.
 * The router, toasts and useMe are mocked, and api.post is replaced in each test, so nothing reaches a server.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LoginPage from "@/app/login/page";
import { ApiError, api } from "@/lib/api";
import type { User } from "@/lib/types";

// vi.mock calls are moved to the top of the file, so what they use must be created with vi.hoisted.
// state.me is the signed-in user the page will see; null means nobody is signed in.
const mocks = vi.hoisted(() => ({
  replace: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
  state: { me: null as User | null },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace, push: vi.fn(), refresh: vi.fn(), back: vi.fn() }),
}));

vi.mock("@/lib/hooks", () => ({
  useMe: () => ({ data: mocks.state.me, isLoading: false, isError: false }),
}));

vi.mock("sonner", () => ({
  toast: { success: mocks.toastSuccess, error: mocks.toastError },
}));

const USER: User = {
  id: "11111111-1111-1111-1111-111111111111",
  email: "ada@example.com",
  name: "Ada Lovelace",
  timezone: "UTC",
  created_at: "2026-01-01T00:00:00Z",
};

/** Renders the page with a fresh query cache and returns the cache, so a test can check what was stored in it. */
function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={qc}>
      <LoginPage />
    </QueryClientProvider>,
  );
  return qc;
}

beforeEach(() => {
  mocks.replace.mockReset();
  mocks.toastSuccess.mockReset();
  mocks.toastError.mockReset();
  mocks.state.me = null;
});

describe("LoginPage", () => {
  it("starts in sign-in mode and submits credentials", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue(USER);
    const qc = renderPage();
    const user = userEvent.setup();

    expect(screen.getByRole("heading", { name: "Sign in to your runway" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "Password123!");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(post).toHaveBeenCalledWith("/auth/login", { email: "ada@example.com", password: "Password123!" }));
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/dashboard"));
    // The page must store the user it got back, so the app starts without another request.
    expect(qc.getQueryData(["me"])).toEqual(USER);
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Welcome back, Ada.");
    expect(mocks.toastError).not.toHaveBeenCalled();
  });

  it("validates registration fields before calling the API, then registers", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ ...USER, email: "new@example.com", name: "Grace Hopper" });
    renderPage();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Create an account" }));
    expect(screen.getByRole("heading", { name: "Start flying in under a minute" })).toBeInTheDocument();
    expect(screen.getByLabelText("Your name")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Email"), "new@example.com");
    await user.type(screen.getByLabelText("Password"), "Password123!");
    await user.click(screen.getByRole("button", { name: "Create my workspace" }));
    // The name is still empty: the page must stop before calling the API.
    expect(mocks.toastError).toHaveBeenCalledWith("Tell us your name so the briefs feel human.");
    expect(post).not.toHaveBeenCalled();

    // Now the name is filled in, but the password is too short.
    await user.type(screen.getByLabelText("Your name"), "Grace Hopper");
    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "short");
    await user.click(screen.getByRole("button", { name: "Create my workspace" }));
    expect(mocks.toastError).toHaveBeenCalledWith("Passwords need at least 8 characters.");
    expect(post).not.toHaveBeenCalled();

    // Everything is valid, so the account is created.
    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "Password123!");
    await user.click(screen.getByRole("button", { name: "Create my workspace" }));

    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        "/auth/register",
        expect.objectContaining({
          email: "new@example.com",
          name: "Grace Hopper",
          password: "Password123!",
          timezone: expect.any(String),
        }),
      ),
    );
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/dashboard"));
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Welcome aboard, Grace.");
  });

  it("surfaces API errors and stays on the page", async () => {
    vi.spyOn(api, "post").mockRejectedValue(new ApiError("Invalid email or password.", 401, "invalid_credentials"));
    renderPage();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(mocks.toastError).toHaveBeenCalledWith("Invalid email or password."));
    expect(mocks.replace).not.toHaveBeenCalled();
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
  });

  it("redirects an already-authenticated visitor straight to the dashboard", async () => {
    mocks.state.me = USER;
    renderPage();
    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/dashboard"));
  });

  it("can switch back from register to login and reset the form state", async () => {
    renderPage();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Create an account" }));
    expect(screen.getByRole("button", { name: "Sign in instead" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sign in instead" }));
    expect(screen.getByRole("heading", { name: "Sign in to your runway" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();
  });
});
