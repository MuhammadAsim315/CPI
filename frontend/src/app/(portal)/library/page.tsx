"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useMe } from "@/components/app-shell";
import { Alert, Card, ClassificationBadge, EmptyState, Input, PageHeader, Spinner } from "@/components/ui";
import { formatDate } from "@/lib/api";
import { useApi, useOrgRefs } from "@/lib/hooks";
import type { DocumentPage } from "@/lib/types";

function LibraryInner() {
  const me = useMe();
  const params = useSearchParams();
  const { deptName } = useOrgRefs();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);

  const qs = new URLSearchParams({ page_size: "100" });
  if (query) qs.set("q", query);
  const { data, error, loading } = useApi<DocumentPage>(`/documents?${qs}`);
  // Admins also see not-yet-indexed documents in /documents; the library shows only readable ones.
  const items = data?.items.filter((d) => d.current_version !== null) ?? [];

  return (
    <div>
      <PageHeader
        title="Policy library"
        description={
          me.is_admin
            ? "As HR/Admin you can read every policy of your organisation."
            : `Policies available to you as ${me.role?.name ?? "a user without a role"}${me.department ? ` in ${me.department.name}` : ""} with ${me.clearance_label} clearance.`
        }
      />

      {params.get("welcome") && !me.is_admin && (
        <div className="mb-6">
          <Alert tone="success" title={`Welcome to ${me.company.name}, ${me.name.split(" ")[0]}!`}>
            You currently see company-wide public policies. Your HR team can grant access to more documents by assigning your
            department and clearance.
          </Alert>
        </div>
      )}

      <div className="mb-4 max-w-sm">
        <Input aria-label="Search policies" placeholder="Search policies…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>

      {error && <Alert>{error}</Alert>}
      {loading && !data ? (
        <div className="flex justify-center p-12 text-slate-400"><Spinner /></div>
      ) : items.length === 0 ? (
        <Card>
          <EmptyState
            title={query ? "No policies match your search" : "No policies available yet"}
            description={query ? undefined : "When your HR team publishes policies you are allowed to read, they will appear here."}
          />
        </Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((d) => (
            <Link key={d.document_id} href={`/library/${d.document_id}`} className="group">
              <Card className="flex h-full flex-col p-5 transition group-hover:shadow-md group-hover:ring-brand-200">
                <div className="flex items-start justify-between gap-3">
                  <h2 className="font-semibold text-slate-900 group-hover:text-brand-700">{d.title}</h2>
                  <ClassificationBadge label={d.classification_label} />
                </div>
                {d.description && <p className="mt-2 line-clamp-2 text-sm text-slate-600">{d.description}</p>}
                <div className="mt-auto pt-4 text-xs text-slate-500">
                  {deptName(d.department_id)} · v{d.current_version}
                  {d.latest_version?.effective_date && ` · effective ${formatDate(d.latest_version.effective_date)}`}
                </div>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

export default function LibraryPage() {
  return (
    <Suspense>
      <LibraryInner />
    </Suspense>
  );
}
