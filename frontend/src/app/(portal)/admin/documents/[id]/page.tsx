"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { FileDrop, ProgressBar } from "@/components/file-drop";
import { PipelineStepper, VersionStats } from "@/components/pipeline";
import { ClassificationPicker, DepartmentSelect, RolePicker } from "@/components/permission-fields";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  ClassificationBadge,
  Field,
  IN_PROGRESS,
  Input,
  PageHeader,
  Spinner,
  StatusBadge,
  Textarea,
} from "@/components/ui";
import { api, ApiError, formatBytes, formatDate, uploadWithProgress } from "@/lib/api";
import { useApi, useOrgRefs, usePolling } from "@/lib/hooks";
import type { ChunkOut, DocumentDetail, UploadAccepted } from "@/lib/types";

type Panel = null | "edit" | "version" | "archive";

function DetailInner() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const { departments, roles, deptName, roleName } = useOrgRefs();
  const { data: doc, error, loading, reload } = useApi<DocumentDetail>(`/documents/${id}`);
  const [panel, setPanel] = useState<Panel>(null);
  const [notice, setNotice] = useState<{ tone: "success" | "error" | "info"; text: string } | null>(
    params.get("uploaded") ? { tone: "info", text: "Upload received. The document is being processed. This page updates automatically." } : null,
  );

  const latest = doc?.versions[0];
  const processing = Boolean(latest && IN_PROGRESS.has(latest.ingestion_status));
  usePolling(reload, processing, 2000);

  // When processing finishes, replace the "being processed" notice with the result.
  const [wasProcessing, setWasProcessing] = useState(false);
  useEffect(() => {
    if (processing) setWasProcessing(true);
    else if (wasProcessing && latest) {
      setWasProcessing(false);
      setNotice(
        latest.ingestion_status === "indexed"
          ? { tone: "success", text: `Version ${latest.version_no} is indexed and now available to permitted users.` }
          : { tone: "error", text: `Version ${latest.version_no} could not be processed.` },
      );
    }
  }, [processing, wasProcessing, latest]);

  if (loading && !doc) return <div className="flex justify-center p-16 text-slate-400"><Spinner /></div>;
  if (error || !doc) {
    return (
      <div>
        <PageHeader title="Document" back={{ href: "/admin/documents", label: "All documents" }} />
        <Alert>{error ?? "Document not found"}</Alert>
      </div>
    );
  }

  const archived = doc.status === "archived";

  async function reindex() {
    try {
      await api(`/documents/${id}/reindex`, { method: "POST" });
      setNotice({ tone: "info", text: "Re-indexing started. Unchanged sections reuse their existing embeddings." });
      void reload();
    } catch (e) {
      setNotice({ tone: "error", text: e instanceof ApiError ? e.message : "Could not start re-indexing" });
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        back={{ href: "/admin/documents", label: "All documents" }}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <span className="break-words">{doc.title}</span>
            <ClassificationBadge label={doc.classification_label} />
            {archived && <StatusBadge status="archived" />}
          </span>
        }
        description={doc.description ?? undefined}
        action={
          !archived && (
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" size="sm" onClick={() => setPanel(panel === "edit" ? null : "edit")}>Edit details</Button>
              <Button variant="secondary" size="sm" disabled={processing} onClick={() => setPanel(panel === "version" ? null : "version")}>Upload new version</Button>
              <Button variant="secondary" size="sm" disabled={processing || doc.current_version === null} onClick={reindex}>Re-index</Button>
              <Button variant="ghost" size="sm" className="text-red-600 hover:bg-red-50 hover:text-red-700" onClick={() => setPanel(panel === "archive" ? null : "archive")}>Archive</Button>
            </div>
          )
        }
      />

      {notice && <Alert tone={notice.tone}>{notice.text}</Alert>}

      {panel === "edit" && (
        <EditPanel
          doc={doc}
          departments={departments.data ?? []}
          roles={roles.data ?? []}
          onCancel={() => setPanel(null)}
          onSaved={(msg) => { setPanel(null); setNotice({ tone: "success", text: msg }); void reload(); }}
        />
      )}
      {panel === "version" && (
        <NewVersionPanel
          documentId={doc.document_id}
          nextVersion={doc.latest_version_no + 1}
          onCancel={() => setPanel(null)}
          onUploaded={() => { setPanel(null); setNotice({ tone: "info", text: "New version received. Only changed sections will be re-embedded." }); void reload(); }}
        />
      )}
      {panel === "archive" && (
        <Card className="p-6 ring-red-200">
          <h2 className="font-semibold text-red-700">Archive “{doc.title}”?</h2>
          <p className="mt-1 text-sm text-slate-600">
            It is removed from the search index immediately: employees will no longer see it and the AI assistant will not use it.
            The version history and audit trail are kept.
          </p>
          <ArchiveActions id={doc.document_id} onDone={() => router.push("/admin/documents")} onCancel={() => setPanel(null)} />
        </Card>
      )}

      {latest && (
        <Card>
          <CardHeader
            title={`Processing: version ${latest.version_no}`}
            description={latest.change_note ?? latest.original_filename}
            action={<StatusBadge status={latest.ingestion_status} />}
          />
          <div className="space-y-6 p-5">
            <PipelineStepper status={latest.ingestion_status} />
            {latest.ingestion_status === "failed" && (
              <Alert title="Processing failed">
                {latest.error_message ?? "Unknown error"}
                {doc.current_version !== null && ` Version ${doc.current_version} is still being served.`}
              </Alert>
            )}
            {latest.error_message && latest.ingestion_status !== "failed" && (
              <Alert tone="warning">{latest.error_message}</Alert>
            )}
            {(latest.ingestion_status === "indexed" || latest.ingestion_status === "superseded") && <VersionStats v={latest} />}
          </div>
        </Card>
      )}

      <Card>
        <CardHeader title="Access rules" description="Applied to every section in the search index." />
        <dl className="grid gap-6 p-5 sm:grid-cols-4">
          <div>
            <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">Classification</dt>
            <dd className="mt-1.5"><ClassificationBadge label={doc.classification_label} /></dd>
          </div>
          <div>
            <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">Department</dt>
            <dd className="mt-1.5 text-sm text-slate-900">{deptName(doc.department_id)}</dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">Allowed roles</dt>
            <dd className="mt-1.5 flex flex-wrap gap-1.5">
              {doc.allowed_role_ids.map((r) => <Badge key={r} className="bg-slate-50 text-slate-700 ring-slate-200">{roleName(r)}</Badge>)}
            </dd>
          </div>
        </dl>
      </Card>

      <Card>
        <CardHeader title="Version history" description={doc.current_version ? `Version ${doc.current_version} is currently served to users.` : "No version has been indexed yet."} />
        <div className="overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-5 py-3">Version</th>
                <th className="px-5 py-3">Status</th>
                <th className="px-5 py-3">Uploaded</th>
                <th className="px-5 py-3">Effective</th>
                <th className="px-5 py-3">File</th>
                <th className="px-5 py-3">Sections</th>
                <th className="px-5 py-3"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {doc.versions.map((v) => (
                <tr key={v.version_no}>
                  <td className="px-5 py-3 font-medium text-slate-900">
                    v{v.version_no}
                    {v.version_no === doc.current_version && <Badge className="ml-2 bg-emerald-50 text-emerald-700 ring-emerald-200">current</Badge>}
                    {v.change_note && <p className="max-w-56 truncate text-xs font-normal text-slate-500" title={v.change_note}>{v.change_note}</p>}
                  </td>
                  <td className="px-5 py-3"><StatusBadge status={v.ingestion_status} /></td>
                  <td className="whitespace-nowrap px-5 py-3 text-slate-600">{formatDate(v.uploaded_at, true)}</td>
                  <td className="whitespace-nowrap px-5 py-3 text-slate-600">{formatDate(v.effective_date)}</td>
                  <td className="px-5 py-3 text-slate-600">
                    <span className="block max-w-48 truncate" title={v.original_filename}>{v.original_filename}</span>
                    <span className="text-xs text-slate-400">{formatBytes(v.file_size)}{v.page_count ? ` · ${v.page_count} p.` : ""}</span>
                  </td>
                  <td className="px-5 py-3 text-slate-600">
                    {v.stats ? `${v.stats.chunks} (${v.stats.embedded} new, ${v.stats.reused} reused)` : "—"}
                  </td>
                  <td className="whitespace-nowrap px-5 py-3 text-right">
                    {/* download goes through the authenticated proxy; the backend audits every download */}
                    <a href={`/api/backend/documents/${doc.document_id}/versions/${v.version_no}/file`} className="text-sm font-medium text-brand-700 hover:text-brand-800">
                      Download
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {doc.current_version !== null && <ChunksPreview documentId={doc.document_id} versionNo={doc.current_version} />}
    </div>
  );
}

/* ------------------------------------------------------------------ panels */

function EditPanel({ doc, departments, roles, onCancel, onSaved }: {
  doc: DocumentDetail;
  departments: { id: number; name: string }[];
  roles: { id: number; name: string }[];
  onCancel: () => void;
  onSaved: (msg: string) => void;
}) {
  const [title, setTitle] = useState(doc.title);
  const [description, setDescription] = useState(doc.description ?? "");
  const [classification, setClassification] = useState(doc.classification);
  const [department, setDepartment] = useState<number | null>(doc.department_id);
  const [roleIds, setRoleIds] = useState<number[]>(doc.allowed_role_ids);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!title.trim()) return setError("Title is required.");
    if (roleIds.length === 0) return setError("Select at least one role.");
    const patch: Record<string, unknown> = {};
    if (title.trim() !== doc.title) patch.title = title.trim();
    if ((description.trim() || null) !== doc.description) patch.description = description.trim() || null;
    if (classification !== doc.classification) patch.classification = classification;
    if (department !== doc.department_id) patch.department_id = department;
    if ([...roleIds].sort().join() !== [...doc.allowed_role_ids].sort().join()) patch.allowed_role_ids = roleIds;
    if (Object.keys(patch).length === 0) return onCancel();
    setSaving(true);
    setError(null);
    try {
      await api(`/documents/${doc.document_id}`, { method: "PATCH", body: JSON.stringify(patch) });
      const permissionChange = ["classification", "department_id", "allowed_role_ids"].some((k) => k in patch);
      onSaved(
        permissionChange
          ? "Saved. The new access rules are already enforced in search. No re-processing was needed."
          : patch.title
            ? "Saved. The document is being re-indexed with its new title."
            : "Saved.",
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save");
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader title="Edit details and access" />
      <form onSubmit={save} className="space-y-5 p-5" noValidate>
        {error && <Alert>{error}</Alert>}
        <Field label="Title" htmlFor="edit-title" required>
          <Input id="edit-title" value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="Description" htmlFor="edit-desc">
          <Textarea id="edit-desc" value={description} maxLength={2000} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <ClassificationPicker value={classification} onChange={setClassification} />
        <DepartmentSelect departments={departments} value={department} onChange={setDepartment} />
        <RolePicker roles={roles} value={roleIds} onChange={setRoleIds} />
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
          <Button type="submit" loading={saving}>Save changes</Button>
        </div>
      </form>
    </Card>
  );
}

function NewVersionPanel({ documentId, nextVersion, onCancel, onUploaded }: { documentId: number; nextVersion: number; onCancel: () => void; onUploaded: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [effectiveDate, setEffectiveDate] = useState("");
  const [note, setNote] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!file) return setFileError(fileError ?? "Choose a PDF to upload.");
    const form = new FormData();
    form.append("file", file, file.name);
    if (effectiveDate) form.append("effective_date", effectiveDate);
    if (note.trim()) form.append("change_note", note.trim());
    setError(null);
    setProgress(0);
    try {
      await uploadWithProgress<UploadAccepted>(`/documents/${documentId}/versions`, form, setProgress);
      onUploaded();
    } catch (err) {
      setProgress(null);
      setError(err instanceof ApiError ? err.message : "Upload failed");
    }
  }

  const uploading = progress !== null;
  return (
    <Card>
      <CardHeader title={`Upload version ${nextVersion}`} description="The current version keeps serving users until the new one is fully indexed." />
      <form onSubmit={submit} className="space-y-5 p-5" noValidate>
        {error && <Alert>{error}</Alert>}
        <FileDrop file={file} disabled={uploading} onFile={(f, err) => { setFile(err ? null : f); setFileError(err); }} />
        {fileError && <p className="text-sm text-red-600" role="alert">{fileError}</p>}
        <div className="grid gap-5 sm:grid-cols-2">
          <Field label="Effective date" htmlFor="v-eff">
            <Input id="v-eff" type="date" value={effectiveDate} disabled={uploading} onChange={(e) => setEffectiveDate(e.target.value)} />
          </Field>
          <Field label="What changed?" htmlFor="v-note" hint="e.g. “Annual leave increased to 25 days”">
            <Input id="v-note" value={note} maxLength={1000} disabled={uploading} onChange={(e) => setNote(e.target.value)} />
          </Field>
        </div>
        {uploading && <ProgressBar value={progress! < 100 ? progress : null} label={progress! < 100 ? "Uploading…" : "Verifying…"} />}
        <div className="flex justify-end gap-3">
          <Button type="button" variant="secondary" onClick={onCancel} disabled={uploading}>Cancel</Button>
          <Button type="submit" loading={uploading}>Upload version {nextVersion}</Button>
        </div>
      </form>
    </Card>
  );
}

function ArchiveActions({ id, onDone, onCancel }: { id: number; onDone: () => void; onCancel: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="mt-4">
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <div className="flex gap-3">
        <Button
          variant="danger"
          loading={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await api(`/documents/${id}`, { method: "DELETE" });
              onDone();
            } catch (e) {
              setError(e instanceof ApiError ? e.message : "Could not archive");
              setBusy(false);
            }
          }}
        >
          Yes, archive document
        </Button>
        <Button variant="secondary" onClick={onCancel} disabled={busy}>Cancel</Button>
      </div>
    </div>
  );
}

function ChunksPreview({ documentId, versionNo }: { documentId: number; versionNo: number }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<{ total: number; items: ChunkOut[] } | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function toggle() {
    setOpen(!open);
    if (!data && !open) {
      try {
        setData(await api(`/documents/${documentId}/versions/${versionNo}/chunks?limit=200`));
      } catch (e) {
        setError(e instanceof ApiError ? e.message : "Could not load sections");
      }
    }
  }

  return (
    <Card>
      <CardHeader
        title="Indexed sections"
        description={`What the search index and AI assistant see for version ${versionNo}, after personal data was removed.`}
        action={<Button variant="secondary" size="sm" onClick={toggle}>{open ? "Hide" : "Show sections"}</Button>}
      />
      {open && (
        <div className="divide-y divide-slate-100">
          {error && <div className="p-5"><Alert>{error}</Alert></div>}
          {!data && !error && <div className="flex justify-center p-8 text-slate-400"><Spinner /></div>}
          {data?.items.map((c) => (
            <div key={c.chunk_id} className="p-5">
              <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <Badge className="bg-slate-100 text-slate-700 ring-slate-200">#{c.chunk_index + 1}</Badge>
                {c.heading_path && <span className="font-medium text-slate-700">{c.heading_path}</span>}
                <span>· page {c.page_start}{c.page_end !== c.page_start ? `–${c.page_end}` : ""}</span>
                <span>· {c.token_count} tokens</span>
              </div>
              <p className="whitespace-pre-line text-sm leading-6 text-slate-700">{c.text}</p>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

export default function DocumentDetailPage() {
  return (
    <Suspense>
      <DetailInner />
    </Suspense>
  );
}
