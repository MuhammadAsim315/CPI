"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useState, type ReactNode } from "react";

import { Logo } from "@/components/logo";
import { cn } from "@/components/ui";
import { authCall } from "@/lib/api";
import type { Me } from "@/lib/types";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext)!;

type NavItem = { href: string; label: string; icon: ReactNode; admin?: boolean };

const icon = (d: string) => (
  <svg viewBox="0 0 24 24" className="h-5 w-5 shrink-0" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const NAV: NavItem[] = [
  { href: "/admin/documents", label: "Documents", admin: true, icon: icon("M7 3h7l5 5v13H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm7 0v5h5M9 13h6M9 17h6") },
  { href: "/admin/documents/upload", label: "Upload", admin: true, icon: icon("M12 16V4m0 0-4 4m4-4 4 4M5 20h14") },
  { href: "/admin/users", label: "Users & access", admin: true, icon: icon("M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm13 9v-1a4 4 0 0 0-3-3.9M16 4.1a3 3 0 0 1 0 5.8") },
  { href: "/library", label: "Policy library", icon: icon("M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5v14ZM4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5") },
];

export function AppShell({ me, children }: { me: Me; children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const items = NAV.filter((n) => !n.admin || me.is_admin);
  // most specific match wins (so "Upload" is not also highlighted as "Documents")
  const active = items
    .filter((n) => pathname === n.href || pathname.startsWith(`${n.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.href;

  async function logout() {
    setLoggingOut(true);
    await authCall("logout").catch(() => undefined);
    router.replace("/login?loggedout=1");
    router.refresh();
  }

  const nav = (
    <nav className="flex flex-1 flex-col gap-1 px-3">
      {me.is_admin && <p className="px-3 pb-1 pt-2 text-xs font-medium uppercase tracking-wide text-slate-400">HR / Admin</p>}
      {items.map((item, i) => (
        <div key={item.href}>
          {me.is_admin && !item.admin && items[i - 1]?.admin && (
            <p className="px-3 pb-1 pt-5 text-xs font-medium uppercase tracking-wide text-slate-400">Employee</p>
          )}
          <Link
            href={item.href}
            onClick={() => setOpen(false)}
            aria-current={active === item.href ? "page" : undefined}
            className={cn(
              "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
              active === item.href ? "bg-brand-50 text-brand-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
            )}
          >
            {item.icon}
            {item.label}
          </Link>
        </div>
      ))}
    </nav>
  );

  const userBox = (
    <div className="border-t border-slate-200 p-4">
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 items-center justify-center rounded-full bg-brand-100 text-sm font-semibold text-brand-700" aria-hidden>
          {me.name.split(" ").map((p) => p[0]).slice(0, 2).join("").toUpperCase()}
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-slate-900">{me.name}</p>
          <p className="truncate text-xs text-slate-500">{me.is_admin ? "HR / Admin" : me.role?.name ?? "Employee"} · {me.company.name}</p>
        </div>
      </div>
      <button
        onClick={logout}
        disabled={loggingOut}
        className="mt-3 w-full rounded-lg px-3 py-2 text-left text-sm text-slate-600 hover:bg-slate-100 hover:text-slate-900 disabled:opacity-60"
      >
        {loggingOut ? "Logging out…" : "Log out"}
      </button>
    </div>
  );

  return (
    <MeContext.Provider value={me}>
      <div className="min-h-screen lg:pl-64">
        {/* desktop sidebar */}
        <aside className="fixed inset-y-0 left-0 hidden w-64 flex-col border-r border-slate-200 bg-white lg:flex">
          <div className="px-6 py-5"><Logo /></div>
          {nav}
          {userBox}
        </aside>

        {/* mobile top bar + drawer */}
        <div className="sticky top-0 z-30 flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 lg:hidden">
          <Logo />
          <button onClick={() => setOpen(true)} className="rounded-lg p-2 text-slate-600 hover:bg-slate-100" aria-label="Open menu">
            {icon("M4 6h16M4 12h16M4 18h16")}
          </button>
        </div>
        {open && (
          <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true">
            <div className="absolute inset-0 bg-slate-900/40" onClick={() => setOpen(false)} />
            <aside className="absolute inset-y-0 left-0 flex w-72 flex-col bg-white">
              <div className="flex items-center justify-between px-6 py-5">
                <Logo />
                <button onClick={() => setOpen(false)} className="rounded-lg p-1 text-slate-500 hover:bg-slate-100" aria-label="Close menu">
                  {icon("M6 6l12 12M18 6 6 18")}
                </button>
              </div>
              {nav}
              {userBox}
            </aside>
          </div>
        )}

        <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-10">{children}</main>
      </div>
    </MeContext.Provider>
  );
}
