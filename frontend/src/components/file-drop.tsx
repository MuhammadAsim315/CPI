"use client";

import { useRef, useState, type DragEvent } from "react";

import { cn } from "@/components/ui";
import { formatBytes } from "@/lib/api";

// Shown and checked in the browser for instant feedback; the backend is authoritative.
// On Vercel set NEXT_PUBLIC_MAX_UPLOAD_MB=4 (serverless request bodies are capped at 4.5 MB).
export const MAX_UPLOAD_MB = Number(process.env.NEXT_PUBLIC_MAX_UPLOAD_MB ?? 25);

/** Quick client-side checks for instant feedback. The server re-validates everything. */
export async function checkPdf(file: File): Promise<string | null> {
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return `The file is larger than ${MAX_UPLOAD_MB} MB.`;
  if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") return "Only PDF documents can be uploaded.";
  const head = new Uint8Array(await file.slice(0, 1024).arrayBuffer());
  const text = new TextDecoder("latin1").decode(head);
  if (!text.includes("%PDF-")) return "This file is not a valid PDF.";
  return null;
}

export function FileDrop({ file, onFile, disabled }: { file: File | null; onFile: (f: File | null, error: string | null) => void; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  async function take(f: File | undefined) {
    if (!f) return;
    onFile(f, await checkPdf(f));
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    if (!disabled) void take(e.dataTransfer.files?.[0]);
  }

  return (
    <div
      onDragOver={(e) => { e.preventDefault(); if (!disabled) setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={onDrop}
      className={cn(
        "relative rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors",
        over ? "border-brand-500 bg-brand-50" : "border-slate-300 bg-slate-50/50",
        disabled && "opacity-60",
      )}
    >
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        className="sr-only"
        id="file-input"
        disabled={disabled}
        onChange={(e) => void take(e.target.files?.[0])}
      />
      {file ? (
        <div className="flex items-center justify-center gap-4 text-left">
          <div className="flex h-12 w-10 shrink-0 items-center justify-center rounded-md bg-red-100 text-[10px] font-bold text-red-700">PDF</div>
          <div className="min-w-0">
            <p className="truncate font-medium text-slate-900">{file.name}</p>
            <p className="text-sm text-slate-500">{formatBytes(file.size)}</p>
          </div>
          {!disabled && (
            <button type="button" onClick={() => { onFile(null, null); if (input.current) input.current.value = ""; }} className="ml-2 rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-slate-200 hover:text-slate-800">
              Remove
            </button>
          )}
        </div>
      ) : (
        <label htmlFor="file-input" className="block cursor-pointer">
          <svg viewBox="0 0 24 24" className="mx-auto h-10 w-10 text-slate-400" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
            <path d="M12 16V4m0 0-4 4m4-4 4 4M5 20h14" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <p className="mt-3 text-sm text-slate-700">
            <span className="font-semibold text-brand-700">Choose a PDF</span> or drag it here
          </p>
          <p className="mt-1 text-xs text-slate-500">PDF only, up to {MAX_UPLOAD_MB} MB. Text-based PDFs (scanned images are not supported yet).</p>
        </label>
      )}
    </div>
  );
}

export function ProgressBar({ value, label }: { value: number | null; label: string }) {
  return (
    <div>
      <div className="mb-1.5 flex justify-between text-xs text-slate-600">
        <span>{label}</span>
        {value !== null && <span>{value}%</span>}
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-valuenow={value ?? undefined} aria-valuemin={0} aria-valuemax={100}>
        {value === null ? (
          <div className="animate-indeterminate h-full w-2/5 rounded-full bg-brand-600" />
        ) : (
          <div className="h-full rounded-full bg-brand-600 transition-all" style={{ width: `${value}%` }} />
        )}
      </div>
    </div>
  );
}
