import Link from "next/link";

import { Logo } from "@/components/logo";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[1fr_1.1fr]">
      <aside className="relative hidden overflow-hidden bg-brand-900 p-10 text-white lg:flex lg:flex-col lg:justify-between">
        <Link href="/"><Logo inverted /></Link>
        <div className="max-w-md">
          <h2 className="text-3xl font-semibold leading-tight">Policies your people can trust, answers they are allowed to see.</h2>
          <ul className="mt-8 space-y-3 text-sm text-brand-100">
            <li>• Personal data is removed before anything becomes searchable</li>
            <li>• Access follows department, role and security clearance</li>
            <li>• Every action is recorded in an audit trail</li>
          </ul>
        </div>
        <p className="text-xs text-brand-200">All processing happens inside your company network.</p>
        <div className="pointer-events-none absolute -right-24 -top-24 h-80 w-80 rounded-full bg-brand-700/50 blur-3xl" aria-hidden />
      </aside>
      <main className="flex items-center justify-center px-6 py-12">
        <div className="w-full max-w-md">
          <Link href="/" className="mb-10 inline-block lg:hidden"><Logo /></Link>
          {children}
        </div>
      </main>
    </div>
  );
}
