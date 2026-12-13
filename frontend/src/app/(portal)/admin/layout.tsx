import { redirect } from "next/navigation";

import { getMe } from "@/lib/server";

// HR/Admin area. Employees are redirected to the policy library.
export default async function AdminLayout({ children }: { children: React.ReactNode }) {
  const me = await getMe();
  if (!me) redirect("/login?expired=1");
  if (!me.is_admin) redirect("/library");
  return children;
}
