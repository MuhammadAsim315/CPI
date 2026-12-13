"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState, type FormEvent } from "react";

import { Alert, Button, Field, Input, cn } from "@/components/ui";
import { ApiError, authCall } from "@/lib/api";
import type { Me } from "@/lib/types";

type Mode = "create" | "join";

/** Mirrors the backend password policy (app/core/passwords.py) for instant feedback. */
function passwordChecks(pw: string) {
  return [
    { ok: pw.length >= 10, label: "At least 10 characters" },
    { ok: /[A-Za-z]/.test(pw) && /\d/.test(pw), label: "Contains a letter and a number" },
    { ok: pw.length >= 14 || (/[^A-Za-z0-9]/.test(pw) && pw.length >= 10), label: "Longer, or includes a symbol (recommended)" },
  ];
}

export function SignupForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [mode, setMode] = useState<Mode>(params.get("mode") === "join" ? "join" : "create");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const checks = useMemo(() => passwordChecks(password), [password]);
  const mismatch = confirm.length > 0 && confirm !== password;

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);
    if (!checks[0].ok || !checks[1].ok) return setError("Please choose a stronger password.");
    if (password !== confirm) return setError("Passwords do not match.");
    const f = new FormData(e.currentTarget);
    const common = { name: String(f.get("name") ?? ""), email: String(f.get("email") ?? ""), password };
    setLoading(true);
    try {
      const { user } =
        mode === "create"
          ? await authCall<{ user: Me }>("signup-organization", { ...common, company_name: String(f.get("company_name") ?? "") })
          : await authCall<{ user: Me }>("signup", { ...common, join_code: String(f.get("join_code") ?? "") });
      router.replace(user.is_admin ? "/admin/documents?welcome=1" : "/library?welcome=1");
      router.refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign up failed");
      setLoading(false);
    }
  }

  return (
    <div>
      <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Create your account</h1>
      <p className="mt-1 text-sm text-slate-500">Set up a new organisation, or join your company with the code from your HR admin.</p>

      <div className="mt-6 grid grid-cols-2 gap-1 rounded-lg bg-slate-100 p-1" role="tablist" aria-label="Sign-up type">
        {(["create", "join"] as const).map((m) => (
          <button
            key={m}
            type="button"
            role="tab"
            aria-selected={mode === m}
            onClick={() => { setMode(m); setError(null); }}
            className={cn(
              "rounded-md px-3 py-2 text-sm font-medium transition",
              mode === m ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800",
            )}
          >
            {m === "create" ? "New organisation" : "Join with code"}
          </button>
        ))}
      </div>

      {error && <div className="mt-5"><Alert>{error}</Alert></div>}

      <form onSubmit={onSubmit} className="mt-6 space-y-5" noValidate>
        {mode === "create" ? (
          <Field label="Organisation name" htmlFor="company_name" hint="You will become its HR/Admin and can invite employees." required>
            <Input id="company_name" name="company_name" required minLength={2} maxLength={200} placeholder="ACME Corporation" />
          </Field>
        ) : (
          <Field label="Company join code" htmlFor="join_code" hint="Ask your HR admin for the 12-character code." required>
            <Input id="join_code" name="join_code" required minLength={6} maxLength={32} placeholder="ABCD2345EFGH" className="font-mono uppercase tracking-wider" autoComplete="off" />
          </Field>
        )}
        <Field label="Full name" htmlFor="name" required>
          <Input id="name" name="name" required maxLength={200} autoComplete="name" />
        </Field>
        <Field label="Work email" htmlFor="email" required>
          <Input id="email" name="email" type="email" required autoComplete="email" placeholder="you@company.com" />
        </Field>
        <Field label="Password" htmlFor="password" required>
          <Input id="password" name="password" type="password" required autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          <ul className="mt-2 space-y-1" aria-live="polite">
            {checks.map((c) => (
              <li key={c.label} className={cn("flex items-center gap-2 text-xs", c.ok ? "text-emerald-700" : "text-slate-500")}>
                <span aria-hidden>{c.ok ? "✓" : "○"}</span>
                {c.label}
              </li>
            ))}
          </ul>
        </Field>
        <Field label="Confirm password" htmlFor="confirm" error={mismatch ? "Passwords do not match" : undefined} required>
          <Input id="confirm" name="confirm" type="password" required autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        </Field>
        <Button type="submit" loading={loading} className="w-full">
          {mode === "create" ? "Create organisation" : "Join organisation"}
        </Button>
      </form>

      <p className="mt-8 text-center text-sm text-slate-500">
        Already have an account?{" "}
        <Link href="/login" className="font-medium text-brand-700 hover:text-brand-800">Log in</Link>
      </p>
    </div>
  );
}
