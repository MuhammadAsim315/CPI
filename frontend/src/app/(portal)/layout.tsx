import { redirect } from "next/navigation";

import { AppShell } from "@/components/app-shell";
import { getMe } from "@/lib/server";

// Validates the session with the backend on every request (expired, revoked or
// deactivated sessions are sent back to the login page).
export default async function PortalLayout({ children }: { children: React.ReactNode }) {
  const me = await getMe();
  if (!me) redirect("/login?expired=1");
  return <AppShell me={me}>{children}</AppShell>;
}
