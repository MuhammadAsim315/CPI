"use client";

import { Field, Select, cn } from "@/components/ui";
import { CLASSIFICATIONS, type NamedRef } from "@/lib/types";

const CLASSIFICATION_HELP: Record<number, string> = {
  0: "Anyone in the company with an allowed role",
  1: "Staff with Internal clearance or higher",
  2: "Sensitive. Confidential clearance or higher",
  3: "Highly sensitive. Restricted clearance only",
};

export function ClassificationPicker({ value, onChange, disabled }: { value: number; onChange: (v: number) => void; disabled?: boolean }) {
  return (
    <fieldset>
      <legend className="mb-1.5 block text-sm font-medium text-slate-800">
        Security classification<span className="ml-0.5 text-red-600" aria-hidden>*</span>
      </legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {CLASSIFICATIONS.map((c) => (
          <label
            key={c.value}
            className={cn(
              "flex cursor-pointer gap-3 rounded-lg p-3 ring-1 ring-inset transition",
              value === c.value ? "bg-brand-50 ring-2 ring-brand-600" : "bg-white ring-slate-300 hover:bg-slate-50",
              disabled && "cursor-not-allowed opacity-60",
            )}
          >
            <input type="radio" name="classification" className="mt-0.5 accent-brand-600" checked={value === c.value} onChange={() => onChange(c.value)} disabled={disabled} />
            <span>
              <span className="block text-sm font-medium text-slate-900">{c.label}</span>
              <span className="block text-xs text-slate-500">{CLASSIFICATION_HELP[c.value]}</span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function DepartmentSelect({ departments, value, onChange, disabled }: { departments: NamedRef[]; value: number | null; onChange: (v: number | null) => void; disabled?: boolean }) {
  return (
    <Field label="Department" htmlFor="department" hint="Company-wide policies apply to every department.">
      <Select id="department" value={value ?? ""} disabled={disabled} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}>
        <option value="">Company-wide (all departments)</option>
        {departments.map((d) => (
          <option key={d.id} value={d.id}>{d.name}</option>
        ))}
      </Select>
    </Field>
  );
}

export function RolePicker({ roles, value, onChange, disabled, error }: { roles: NamedRef[]; value: number[]; onChange: (v: number[]) => void; disabled?: boolean; error?: string }) {
  const all = roles.length > 0 && value.length === roles.length;
  const toggle = (id: number) => onChange(value.includes(id) ? value.filter((v) => v !== id) : [...value, id]);
  return (
    <fieldset>
      <div className="mb-1.5 flex items-center justify-between">
        <legend className="text-sm font-medium text-slate-800">
          Allowed roles<span className="ml-0.5 text-red-600" aria-hidden>*</span>
        </legend>
        <button type="button" disabled={disabled} className="text-xs font-medium text-brand-700 hover:text-brand-800" onClick={() => onChange(all ? [] : roles.map((r) => r.id))}>
          {all ? "Clear all" : "Select all"}
        </button>
      </div>
      <div className="flex flex-wrap gap-2">
        {roles.map((r) => {
          const on = value.includes(r.id);
          return (
            <button
              type="button"
              key={r.id}
              disabled={disabled}
              aria-pressed={on}
              onClick={() => toggle(r.id)}
              className={cn(
                "rounded-full px-3 py-1.5 text-sm ring-1 ring-inset transition",
                on ? "bg-brand-600 text-white ring-brand-600" : "bg-white text-slate-700 ring-slate-300 hover:bg-slate-50",
              )}
            >
              {on && <span aria-hidden>✓ </span>}
              {r.name}
            </button>
          );
        })}
      </div>
      <p className={cn("mt-1.5 text-xs", error ? "text-red-600" : "text-slate-500")}>
        {error ?? "Only users with one of these roles can see the document. At least one role is required."}
      </p>
    </fieldset>
  );
}
