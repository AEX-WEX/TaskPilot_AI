/**
 * Root layout of the whole site, login page included: page metadata, global styles and the app-wide
 * providers (data cache, theme, tooltips, toasts).
 */
import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Providers } from "@/components/providers";

// "template" is used when a page sets its own title; "default" when it does not.
export const metadata: Metadata = {
  title: {
    default: "TaskPilot AI — Your day, cleared for takeoff",
    template: "%s · TaskPilot AI",
  },
  description:
    "TaskPilot AI is a local-first task manager with a LangGraph copilot: natural-language capture, explainable priorities, approval-gated planning and a job-application tracker.",
  applicationName: "TaskPilot AI",
};

// Colours the browser's own bar to match the page background (--paper in globals.css).
export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#F6F3EC" },
    { media: "(prefers-color-scheme: dark)", color: "#100F0E" },
  ],
};

// The theme library adds the theme class to <html> before React starts, so the server and browser markup differ
// there on purpose. suppressHydrationWarning silences the warning for that one element.
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen bg-paper font-sans text-ink antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
