"use client";

/** App-wide React providers, mounted once by the root layout: server data cache (TanStack Query), theme, tooltips and toasts. */

import * as React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider, useTheme } from "next-themes";
import { Toaster } from "sonner";
import * as Tooltip from "@radix-ui/react-tooltip";
import { ApiError } from "@/lib/api";

/** Cache settings for all queries. */
function makeClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // Data counts as fresh for 10 seconds, so moving between pages doesn't reload everything.
        staleTime: 10_000,
        refetchOnWindowFocus: true,
        retry: (failureCount, error) => {
          // 4xx answers (not signed in, not found, invalid) won't change by asking again. Network and server errors get 2 retries.
          if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
          return failureCount < 2;
        },
      },
      // Never repeat a change automatically; it could be applied twice.
      mutations: { retry: false },
    },
  });
}

/** Toasts in the app's colours. They stay left of the docked chat (--chat-w). */
function ThemedToaster() {
  const { resolvedTheme } = useTheme();
  return (
    <Toaster
      theme={resolvedTheme === "dark" ? "dark" : "light"}
      position="bottom-right"
      closeButton
      offset={{ bottom: 24, right: "calc(var(--chat-w) + 24px)" }}
      toastOptions={{
        style: {
          background: "var(--surface)",
          color: "var(--ink)",
          border: "1px solid var(--line-strong)",
          borderRadius: "14px",
          fontFamily: "var(--font-sans)",
        },
      }}
    />
  );
}

/** Wraps the whole app. */
export function Providers({ children }: { children: React.ReactNode }) {
  // Created in state, not at module level, so each server request gets its own cache and users never share data.
  const [client] = React.useState(makeClient);
  return (
    <QueryClientProvider client={client}>
      <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
        <Tooltip.Provider delayDuration={250}>
          {children}
          <ThemedToaster />
        </Tooltip.Provider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
