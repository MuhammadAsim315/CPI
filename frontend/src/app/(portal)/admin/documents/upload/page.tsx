"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { FileDrop, ProgressBar } from "@/components/file-drop";
import { ClassificationPicker, DepartmentSelect, RolePicker } from "@/components/permission-fields";
import { Alert, Button, ButtonLink, Card, Field, Input, PageHeader, Spinner, Textarea } from "@/components/ui";
import { ApiError, uploadWithProgress } from "@/lib/api";
import { useOrgRefs } from "@/lib/hooks";
import type { UploadAccepted } from "@/lib/types";

function titleFromFilename(name: string) {
  return name
    .replace(/\.pdf$/i, "")
    .replace(/[_-]+/g, " ")
    .replace(/\s+(v\d+(\.\d+)*|final|draft)\s*$/i, "") // "leave_policy_v2.pdf" -> "Leave Policy"
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export default function UploadPage() {
  const router = useRouter();
  const { departments, roles } = useOrgRefs();

  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [titleTouched, setTitleTouched] = useState(false);
  const [description, setDescription] = useState("");
  const [classification, setClassification] = useState(1);
  const [department, setDepartment] = useState<number | null>(null);
  const [roleIds, setRoleIds] = useState<number[]>([]);
  const [effectiveDate, setEffectiveDate] = useState("");
  const [changeNote, setChangeNote] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const uploading = progress !== null;
  const roleError = submitted && roleIds.length === 0 ? "Select at least one role." : undefined;

  function onFile(f: File | null, err: string | null) {
    setFile(err ? null : f);
    setFileError(err);
    if (f && !err && !titleTouched) setTitle(titleFromFilename(f.name));
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setSubmitted(true);
    setError(null);
    if (!file) return setFileError(fileError ?? "Choose a PDF to upload.");
    if (!title.trim() || roleIds.length === 0) return;

    const form = new FormData();
    form.append("file", file, file.name);
    form.append("title", title.trim());
    form.append("classification", String(classification));
    form.append("allowed_role_ids", roleIds.join(","));
    if (department !== null) form.append("department_id", String(department));
    if (description.trim()) form.append("description", description.trim());
    if (effectiveDate) form.append("effective_date", effectiveDate);
    if (changeNote.trim()) form.append("change_note", changeNote.trim());

    setProgress(0);
    try {
      const res = await uploadWithProgress<UploadAccepted>("/documents", form, setProgress);
      router.push(`/admin/documents/${res.document_id}?uploaded=1`);
    } catch (err) {
      setProgress(null);
      setError(err instanceof ApiError ? err.message : "Upload failed");
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  const refsLoading = departments.loading || roles.loading;

  return (
    <div className="max-w-3xl">
      <PageHeader
        title="Upload a policy document"
        description="The document is checked, stored encrypted, cleaned of personal data, split into sections and indexed for search."
        back={{ href: "/admin/documents", label: "All documents" }}
      />

      {error && <div className="mb-6"><Alert title="Upload failed">{error}</Alert></div>}
      {(departments.error || roles.error) && <div className="mb-6"><Alert>{departments.error ?? roles.error}</Alert></div>}

      <form onSubmit={onSubmit} noValidate className="space-y-6">
        <Card className="p-6">
          <h2 className="mb-4 text-base font-semibold text-slate-900">1. Document file</h2>
          <FileDrop file={file} onFile={onFile} disabled={uploading} />
          {fileError && <p className="mt-2 text-sm text-red-600" role="alert">{fileError}</p>}
        </Card>

        <Card className="space-y-5 p-6">
          <h2 className="text-base font-semibold text-slate-900">2. Details</h2>
          <Field label="Title" htmlFor="title" required error={submitted && !title.trim() ? "Title is required." : undefined}>
            <Input id="title" value={title} maxLength={300} disabled={uploading} onChange={(e) => { setTitle(e.target.value); setTitleTouched(true); }} placeholder="e.g. Leave Policy" />
          </Field>
          <Field label="Description" htmlFor="description" hint="Optional. Shown in the policy library.">
            <Textarea id="description" value={description} maxLength={2000} disabled={uploading} onChange={(e) => setDescription(e.target.value)} />
          </Field>
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Effective date" htmlFor="effective" hint="When this policy takes effect.">
              <Input id="effective" type="date" value={effectiveDate} disabled={uploading} onChange={(e) => setEffectiveDate(e.target.value)} />
            </Field>
            <Field label="Version note" htmlFor="note" hint="Optional, e.g. “Initial release”.">
              <Input id="note" value={changeNote} maxLength={1000} disabled={uploading} onChange={(e) => setChangeNote(e.target.value)} />
            </Field>
          </div>
        </Card>

        <Card className="space-y-6 p-6">
          <div>
            <h2 className="text-base font-semibold text-slate-900">3. Who can access it</h2>
            <p className="mt-0.5 text-sm text-slate-500">These rules are applied inside the search index, so the AI assistant never sees content a user is not allowed to read.</p>
          </div>
          {refsLoading ? (
            <div className="flex items-center gap-2 text-sm text-slate-500"><Spinner className="h-4 w-4" /> Loading departments and roles…</div>
          ) : (
            <>
              <ClassificationPicker value={classification} onChange={setClassification} disabled={uploading} />
              <DepartmentSelect departments={departments.data ?? []} value={department} onChange={setDepartment} disabled={uploading} />
              <RolePicker roles={roles.data ?? []} value={roleIds} onChange={setRoleIds} disabled={uploading} error={roleError} />
            </>
          )}
        </Card>

        {uploading && (
          <Card className="p-6">
            <ProgressBar value={progress! < 100 ? progress : null} label={progress! < 100 ? "Uploading…" : "Verifying and storing the file…"} />
          </Card>
        )}

        <div className="flex items-center justify-end gap-3">
          <ButtonLink href="/admin/documents" variant="secondary">Cancel</ButtonLink>
          <Button type="submit" loading={uploading} disabled={refsLoading}>Upload document</Button>
        </div>
      </form>
    </div>
  );
}
