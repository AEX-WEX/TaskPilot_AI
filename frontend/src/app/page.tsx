/** The site root (/) has no page of its own: it always redirects to the dashboard. */
import { redirect } from "next/navigation";

export default function Home() {
  redirect("/dashboard");
}
