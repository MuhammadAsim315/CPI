import { cn, Spinner } from "@/components/ui";
import { PIPELINE_STAGES, type IngestionStatus, type VersionDetail } from "@/lib/types";

const LABELS: Record<string, { title: string; help: string }> = {
  uploaded: { title: "Uploaded", help: "Validated and stored encrypted" },
  parsed: { title: "Parsed", help: "Text extracted from the PDF" },
  redacted: { title: "PII removed", help: "Names, emails, phones, CNICs hidden" },
  chunked: { title: "Sectioned", help: "Split into ~400-token sections" },
  indexed: { title: "Indexed", help: "Searchable with permissions" },
};

/** Visualises the SRDS ingestion state machine (Uploaded → Parsed → Redacted → Chunked → Indexed). */
export function PipelineStepper({ status }: { status: IngestionStatus }) {
  if (status === "failed") return null; // the failing stage is not recorded; the page shows the error instead
  const done = status === "indexed" || status === "superseded";
  // the backend reports the last COMPLETED stage, so the next one is the one in progress
  const reached = done ? PIPELINE_STAGES.length - 1 : Math.max(0, PIPELINE_STAGES.indexOf(status));

  return (
    <ol className="grid gap-4 sm:grid-cols-5">
      {PIPELINE_STAGES.map((stage, i) => {
        const complete = done || i <= reached;
        const current = !done && i === reached + 1;
        return (
          <li key={stage} className="flex items-start gap-3 sm:flex-col sm:gap-2">
            <div className="flex items-center gap-2 sm:w-full">
              <span
                className={cn(
                  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
                  complete && "bg-emerald-500 text-white",
                  current && "bg-brand-600 text-white",
                  !complete && !current && "bg-slate-200 text-slate-500",
                )}
              >
                {complete ? "✓" : current ? <Spinner className="h-3.5 w-3.5" /> : i + 1}
              </span>
              {i < PIPELINE_STAGES.length - 1 && <span className={cn("hidden h-0.5 flex-1 rounded sm:block", complete ? "bg-emerald-400" : "bg-slate-200")} />}
            </div>
            <div>
              <p className={cn("text-sm font-medium", complete || current ? "text-slate-900" : "text-slate-500")}>{LABELS[stage].title}</p>
              <p className="text-xs text-slate-500">{LABELS[stage].help}</p>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export function VersionStats({ v }: { v: VersionDetail }) {
  if (!v.stats) return null;
  const s = v.stats;
  const pii = Object.entries(s.pii_redacted ?? {});
  const tiles = [
    { label: "Sections indexed", value: s.chunks, sub: `avg ${s.avg_chunk_tokens} tokens` },
    { label: "Newly embedded", value: s.embedded, sub: s.reused ? `${s.reused} reused from previous version` : "all sections new" },
    { label: "Personal data removed", value: s.pii_total, sub: pii.length ? pii.map(([k, n]) => `${n} ${k.toLowerCase().replaceAll("_", " ")}`).join(", ") : "none found" },
    { label: "Processing time", value: v.stage_timings?.total ? `${(v.stage_timings.total / 1000).toFixed(1)} s` : "—", sub: v.page_count ? `${v.page_count} page${v.page_count > 1 ? "s" : ""}` : "" },
  ];
  return (
    <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {tiles.map((t) => (
        <div key={t.label} className="rounded-lg bg-slate-50 p-4 ring-1 ring-inset ring-slate-200">
          <dt className="text-xs font-medium text-slate-500">{t.label}</dt>
          <dd className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{t.value}</dd>
          <dd className="mt-0.5 text-xs text-slate-500">{t.sub}</dd>
        </div>
      ))}
    </dl>
  );
}
