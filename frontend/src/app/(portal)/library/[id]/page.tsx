"use client";

import { useParams } from "next/navigation";

import { Alert, Card, PageHeader, Spinner } from "@/components/ui";
import { formatDate } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import type { DocumentContent } from "@/lib/types";

/** Renders the PII-redacted text of the current version. Paragraph-level formatting only. */
export default function PolicyViewer() {
  const { id } = useParams<{ id: string }>();
  const { data, error, loading } = useApi<DocumentContent>(`/documents/${id}/content`);

  if (loading) return <div className="flex justify-center p-16 text-slate-400"><Spinner /></div>;
  if (error || !data) {
    return (
      <div>
        <PageHeader title="Policy" back={{ href: "/library", label: "Policy library" }} />
        {/* the backend answers 404 for documents the user may not read, so nothing is revealed */}
        <Alert>{error ?? "This policy is not available."}</Alert>
      </div>
    );
  }

  const paragraphs = data.text.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  const isHeading = (p: string) => p.length < 90 && !/[.;,]$/.test(p) && p.split(" ").length <= 10;

  return (
    <div className="max-w-3xl">
      <PageHeader
        back={{ href: "/library", label: "Policy library" }}
        title={data.title}
        description={`Version ${data.version_no}${data.effective_date ? ` · effective ${formatDate(data.effective_date)}` : ""}`}
      />
      <Card className="p-6 sm:p-10">
        <article className="space-y-4 text-[15px] leading-7 text-slate-800">
          {paragraphs.map((p, i) =>
            isHeading(p) ? (
              <h2 key={i} className="pt-3 text-lg font-semibold text-slate-900 first:pt-0">{p}</h2>
            ) : (
              <p key={i} className="whitespace-pre-line">{p}</p>
            ),
          )}
        </article>
      </Card>
      <p className="mt-4 text-xs text-slate-500">
        Personal information (names, contact details, ID numbers) has been replaced with placeholders such as [PERSON] and [EMAIL].
      </p>
    </div>
  );
}
