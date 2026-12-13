"use client";

import { useState, type FormEvent } from "react";

import { useMe } from "@/components/app-shell";
import { Alert, Badge, Button, Card, CardHeader, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api, ApiError, formatDate } from "@/lib/api";
import { useApi, useOrgRefs } from "@/lib/hooks";
import { CLASSIFICATIONS, type NamedRef, type OrgOut, type UserOut } from "@/lib/types";

export default function UsersPage() {
  const me = useMe();
  const org = useApi<OrgOut>("/org");
  const users = useApi<UserOut[]>("/org/users");
  const { departments, roles } = useOrgRefs();
  const [error, setError] = useState<string | null>(null);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Users & access"
        description="Invite employees and control what each person can see. Access is the combination of role, department and security clearance."
      />
      {error && <Alert>{error}</Alert>}

      <div className="grid gap-6 lg:grid-cols-3">
        <JoinCodeCard org={org.data} onRotated={(code) => org.setData((o) => (o ? { ...o, join_code: code } : o))} onError={setError} />
        <RefListCard title="Departments" items={departments.data} path="/org/departments" onCreated={departments.reload} onError={setError} placeholder="e.g. Legal" />
        <RefListCard title="Roles" items={roles.data} path="/org/roles" onCreated={roles.reload} onError={setError} placeholder="e.g. Team Lead" />
      </div>

      <Card>
        <CardHeader
          title={`People${users.data ? ` (${users.data.length})` : ""}`}
          description="Changes apply immediately, including to people who are already logged in."
        />
        {users.loading && !users.data ? (
          <div className="flex justify-center p-10 text-slate-400"><Spinner /></div>
        ) : users.error ? (
          <div className="p-5"><Alert>{users.error}</Alert></div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3">Person</th>
                  <th className="px-5 py-3">Role</th>
                  <th className="px-5 py-3">Department</th>
                  <th className="px-5 py-3">Clearance</th>
                  <th className="px-5 py-3">HR / Admin</th>
                  <th className="px-5 py-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {users.data?.map((u) => (
                  <UserRow
                    key={u.user_id}
                    user={u}
                    isSelf={u.user_id === me.user_id}
                    roles={roles.data ?? []}
                    departments={departments.data ?? []}
                    onChange={(updated) => users.setData((list) => list?.map((x) => (x.user_id === updated.user_id ? updated : x)) ?? null)}
                    onError={setError}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

function JoinCodeCard({ org, onRotated, onError }: { org: OrgOut | null; onRotated: (code: string) => void; onError: (e: string) => void }) {
  const [copied, setCopied] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  async function rotate() {
    setBusy(true);
    try {
      const { join_code } = await api<{ join_code: string }>("/org/join-code", { method: "POST" });
      onRotated(join_code);
      setConfirming(false);
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "Could not rotate the code");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader title="Invite employees" description="New employees sign up with this code." />
      <div className="space-y-4 p-5">
        {!org ? (
          <Spinner className="h-5 w-5 text-slate-400" />
        ) : (
          <>
            <div className="flex items-center gap-2">
              <code className="flex-1 rounded-lg bg-slate-100 px-3 py-2.5 text-center font-mono text-lg tracking-[0.2em] text-slate-900">
                {org.join_code ?? "— none —"}
              </code>
              {org.join_code && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={async () => {
                    await navigator.clipboard.writeText(org.join_code!).catch(() => undefined);
                    setCopied(true);
                    setTimeout(() => setCopied(false), 2000);
                  }}
                >
                  {copied ? "Copied" : "Copy"}
                </Button>
              )}
            </div>
            <p className="text-xs text-slate-500">
              They join as <strong>Employee</strong> with <strong>Public</strong> clearance and no department. Adjust their access below.
            </p>
            {confirming ? (
              <div className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900 ring-1 ring-amber-200">
                The current code will stop working immediately.
                <div className="mt-2 flex gap-2">
                  <Button size="sm" variant="danger" loading={busy} onClick={rotate}>Generate new code</Button>
                  <Button size="sm" variant="secondary" onClick={() => setConfirming(false)}>Cancel</Button>
                </div>
              </div>
            ) : (
              <button onClick={() => setConfirming(true)} className="text-sm font-medium text-brand-700 hover:text-brand-800">
                {org.join_code ? "Generate a new code" : "Generate a code"}
              </button>
            )}
            <p className="border-t border-slate-100 pt-3 text-xs text-slate-500">
              {org.user_count} people · {org.document_count} active documents
            </p>
          </>
        )}
      </div>
    </Card>
  );
}

function RefListCard({ title, items, path, onCreated, onError, placeholder }: {
  title: string;
  items: NamedRef[] | null;
  path: string;
  onCreated: () => void;
  onError: (e: string) => void;
  placeholder: string;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);

  async function add(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      await api(path, { method: "POST", body: JSON.stringify({ name: name.trim() }) });
      setName("");
      onCreated();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : `Could not add to ${title.toLowerCase()}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader title={title} />
      <div className="p-5">
        <div className="mb-4 flex flex-wrap gap-1.5">
          {items === null ? <Spinner className="h-4 w-4 text-slate-400" /> : items.map((i) => (
            <Badge key={i.id} className="bg-slate-50 text-slate-700 ring-slate-200">{i.name}</Badge>
          ))}
        </div>
        <form onSubmit={add} className="flex gap-2">
          <Input aria-label={`New ${title.toLowerCase().slice(0, -1)}`} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder={placeholder} />
          <Button type="submit" variant="secondary" loading={busy} disabled={!name.trim()}>Add</Button>
        </form>
      </div>
    </Card>
  );
}

function UserRow({ user, isSelf, roles, departments, onChange, onError }: {
  user: UserOut;
  isSelf: boolean;
  roles: NamedRef[];
  departments: NamedRef[];
  onChange: (u: UserOut) => void;
  onError: (e: string) => void;
}) {
  const [saving, setSaving] = useState(false);

  async function update(patch: Partial<UserOut>) {
    setSaving(true);
    try {
      onChange(await api<UserOut>(`/org/users/${user.user_id}`, { method: "PATCH", body: JSON.stringify(patch) }));
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "Could not update user");
    } finally {
      setSaving(false);
    }
  }

  return (
    <tr className={user.is_active ? "" : "bg-slate-50/70 text-slate-400"}>
      <td className="min-w-64 px-5 py-3">
        <div className="flex items-center gap-2">
          <p className="font-medium text-slate-900">{user.name}</p>
          {isSelf && <Badge className="bg-brand-50 text-brand-700 ring-brand-200">you</Badge>}
          {saving && <Spinner className="h-3.5 w-3.5 text-slate-400" />}
        </div>
        <p className="text-xs text-slate-500">{user.email} · last login {formatDate(user.last_login_at)}</p>
      </td>
      <td className="px-5 py-3">
        <Select aria-label={`Role of ${user.name}`} value={user.role_id ?? ""} disabled={saving} onChange={(e) => update({ role_id: e.target.value ? Number(e.target.value) : null })} className="min-w-40 py-1.5">
          <option value="">No role</option>
          {roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </Select>
      </td>
      <td className="px-5 py-3">
        <Select aria-label={`Department of ${user.name}`} value={user.department_id ?? ""} disabled={saving} onChange={(e) => update({ department_id: e.target.value ? Number(e.target.value) : null })} className="min-w-48 py-1.5">
          <option value="">No department</option>
          {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </Select>
      </td>
      <td className="px-5 py-3">
        <Select aria-label={`Clearance of ${user.name}`} value={user.clearance} disabled={saving} onChange={(e) => update({ clearance: Number(e.target.value) })} className="min-w-40 py-1.5">
          {CLASSIFICATIONS.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </Select>
      </td>
      <td className="px-5 py-3">
        <input
          type="checkbox"
          aria-label={`${user.name} is HR/Admin`}
          className="h-4 w-4 accent-brand-600"
          checked={user.is_admin}
          disabled={saving || isSelf}
          title={isSelf ? "You cannot remove your own admin rights" : undefined}
          onChange={(e) => update({ is_admin: e.target.checked })}
        />
      </td>
      <td className="whitespace-nowrap px-5 py-3">
        {isSelf ? (
          <Badge className="bg-emerald-50 text-emerald-700 ring-emerald-200">Active</Badge>
        ) : (
        <button
          disabled={saving}
          onClick={() => update({ is_active: !user.is_active })}
          className="text-sm font-medium text-brand-700 hover:text-brand-800 disabled:cursor-not-allowed disabled:text-slate-400"
        >
          {user.is_active ? "Active · Deactivate" : "Inactive · Activate"}
        </button>
        )}
      </td>
    </tr>
  );
}
