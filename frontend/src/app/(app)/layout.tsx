/**
 * Layout for every signed-in page. The "(app)" folder name does not appear in the URL.
 * AppShell draws the menu, chat panel and dialogs, and sends visitors without a session to /login.
 */
import { AppShell } from "@/components/app-shell";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
