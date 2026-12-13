"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useMe } from "@/components/app-shell";
import { Alert, ButtonLink, Card, ClassificationBadge, EmptyState, IN_PROGRESS, Input, PageHeader, Select, Spinner, StatusBadge } from "@/components/ui";
import { formatDate } from "@/lib/api";
import { useApi, useOrgRefs, usePolling } from "@/lib/hooks";
import { CLASSIFICATIONS, type DocumentPage } from "@/lib/types";

const PAGE_SIZE = 20;

function DocumentsInner() {
  const me = useMe();
  const params = useSearchParams();
  const { deptName } = useOrgRefs();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("active");
  const [classification, setClassification] = useState("");
  const [page, setPage] = useState(1);

  // debounce the search box
  useEffect(() => {
    const t = setTimeout(() => { setQuery(q.trim()); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [q]);

  const qs = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE), status });
  if (query) qs.set("q", query);
  if (classification) qs.set("classification", classification);
  const { data, error, loading, reload } = useApi<DocumentPage>(`/documents?${qs}`);

  const processing = data?.items.some((d) => d.latest_version && IN_PROGRESS.has(d.latest_version.ingestion_status)) ?? false;
  usePolling(reload, processing, 3000);

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <div>
      <PageHeader
        title="Documents"
        description={`Policy documents of ${me.company.name}. Uploads are processed in the background; statuses update automatically.`}
        action={<ButtonLink href="/admin/documents/upload">+ Upload document</ButtonLink>}
      />

      {params.get("welcome") && (
        <div className="mb-6">
          <Alert tone="success" title={`Welcome, ${me.name.split(" ")[0]}! Your organisation is ready.`}>
            Upload your first policy below. To invite employees, share the join code from{" "}
            <Link href="/admin/users" className="font-medium underline">Users &amp; access</Link>.
          </Alert>
        </div>
      )}

      <Card>
        <div className="flex flex-wrap gap-3 border-b border-slate-100 p-4">
          <Input aria-label="Search by title" placeholder="Search by title…" value={q} onChange={(e) => setQ(e.target.value)} className="max-w-xs" />
          <Select aria-label="Classification" value={classification} onChange={(e) => { setClassification(e.target.value); setPage(1); }} className="w-44">
            <option value="">All classifications</option>
            {CLASSIFICATIONS.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
          </Select>
          <Select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} className="w-36">
            <option value="active">Active</option>
            <option value="archived">Archived</option>
          </Select>
          {processing && <span className="ml-auto flex items-center gap-2 text-xs text-slate-500"><Spinner className="h-3.5 w-3.5" /> Processing…</span>}
        </div>

        {error && <div className="p-4"><Alert>{error}</Alert></div>}

        {loading && !data ? (
          <div className="flex justify-center p-12 text-slate-400"><Spinner /></div>
        ) : data && data.items.length === 0 ? (
          <EmptyState
            title={query || classification ? "No documents match your filters" : status === "archived" ? "No archived documents" : "No documents yet"}
            description={query || classification || status === "archived" ? undefined : "Upload your first policy PDF to make it searchable for your employees."}
            action={!query && !classification && status === "active" ? <ButtonLink href="/admin/documents/upload">Upload document</ButtonLink> : undefined}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3">Title</th>
                  <th className="px-5 py-3">Classification</th>
                  <th className="px-5 py-3">Department</th>
                  <th className="px-5 py-3">Version</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3">Updated</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data?.items.map((d) => (
                  <tr key={d.document_id} className="hover:bg-slate-50">
                    <td className="max-w-xs px-5 py-3.5">
                      <Link href={`/admin/documents/${d.document_id}`} className="block truncate font-medium text-slate-900 hover:text-brand-700">{d.title}</Link>
                    </td>
                    <td className="px-5 py-3.5"><ClassificationBadge label={d.classification_label} /></td>
                    <td className="px-5 py-3.5 text-slate-600">{deptName(d.department_id)}</td>
                    <td className="px-5 py-3.5 text-slate-600">
                      v{d.latest_version_no}
                      {d.current_version !== null && d.current_version !== d.latest_version_no && <span className="text-xs text-slate-400"> (serving v{d.current_version})</span>}
                    </td>
                    <td className="px-5 py-3.5">
                      <StatusBadge status={d.status === "archived" ? "archived" : d.latest_version?.ingestion_status ?? "uploaded"} />
                    </td>
                    <td className="whitespace-nowrap px-5 py-3.5 text-slate-500">{formatDate(d.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {data && data.total > PAGE_SIZE && (
          <div className="flex items-center justify-between border-t border-slate-100 px-5 py-3 text-sm text-slate-600">
            <span>{data.total} documents</span>
            <div className="flex items-center gap-2">
              <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="rounded-md px-3 py-1 ring-1 ring-slate-300 disabled:opacity-40">Previous</button>
              <span>Page {page} of {pages}</span>
              <button disabled={page >= pages} onClick={() => setPage((p) => p + 1)} className="rounded-md px-3 py-1 ring-1 ring-slate-300 disabled:opacity-40">Next</button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense>
      <DocumentsInner />
    </Suspense>
  );
}
