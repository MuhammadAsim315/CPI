import { redirect } from "next/navigation";

import { Logo } from "@/components/logo";
import { ButtonLink } from "@/components/ui";
import { getMe } from "@/lib/server";

const FEATURES = [
  {
    title: "Secure document ingestion",
    body: "Upload policy PDFs once. They are parsed, stripped of personal data, split into sections and indexed automatically.",
  },
  {
    title: "Permission-aware by design",
    body: "Every document carries its department, classification and allowed roles. People only ever see what they are cleared for.",
  },
  {
    title: "Versioned and auditable",
    body: "Upload new versions without losing history. Every upload, change and download is recorded in the audit log.",
  },
];

export default async function Home() {
  const me = await getMe();
  if (me) redirect(me.is_admin ? "/admin/documents" : "/library");

  return (
    <div className="min-h-screen bg-gradient-to-b from-white to-slate-100">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex items-center gap-2">
          <ButtonLink href="/login" variant="ghost">Log in</ButtonLink>
          <ButtonLink href="/signup">Get started</ButtonLink>
        </nav>
      </header>

      <main className="mx-auto max-w-6xl px-6 pb-24 pt-16">
        <section className="max-w-3xl">
          <p className="mb-4 inline-flex rounded-full bg-brand-50 px-3 py-1 text-xs font-medium text-brand-700 ring-1 ring-inset ring-brand-200">
            Runs entirely inside your company network
          </p>
          <h1 className="text-4xl font-semibold tracking-tight text-slate-900 sm:text-5xl">
            One trusted home for every company policy.
          </h1>
          <p className="mt-5 text-lg leading-8 text-slate-600">
            Corporate Policy Intelligence keeps HR policies, SOPs and handbooks organised, detects contradictions between them,
            and answers employee questions using only the documents each person is allowed to read.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <ButtonLink href="/signup">Create your organisation</ButtonLink>
            <ButtonLink href="/signup?mode=join" variant="secondary">Join with a company code</ButtonLink>
          </div>
        </section>

        <section className="mt-20 grid gap-6 sm:grid-cols-3">
          {FEATURES.map((f) => (
            <div key={f.title} className="rounded-xl bg-white p-6 shadow-sm ring-1 ring-slate-200">
              <h2 className="font-semibold text-slate-900">{f.title}</h2>
              <p className="mt-2 text-sm leading-6 text-slate-600">{f.body}</p>
            </div>
          ))}
        </section>
      </main>
    </div>
  );
}
