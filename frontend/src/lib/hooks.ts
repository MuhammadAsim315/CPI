"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError } from "./api";
import type { NamedRef } from "./types";

/** Fetch JSON from the backend with loading / error state and a reload function. */
export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(path));

  const load = useCallback(async () => {
    if (!path) return;
    try {
      const result = await api<T>(path);
      setData(result);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load data");
    } finally {
      setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    setLoading(Boolean(path));
    void load();
  }, [load, path]);

  return { data, error, loading, reload: load, setData };
}

/** Re-run `fn` every `ms` while `active` is true (used to follow ingestion progress). */
export function usePolling(fn: () => void, active: boolean, ms = 2000) {
  const saved = useRef(fn);
  saved.current = fn;
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => saved.current(), ms);
    return () => clearInterval(id);
  }, [active, ms]);
}

/** Departments and roles of the current organisation (for selects and labels). */
export function useOrgRefs() {
  const departments = useApi<NamedRef[]>("/org/departments");
  const roles = useApi<NamedRef[]>("/org/roles");
  const deptName = (id: number | null) => (id == null ? "Company-wide" : departments.data?.find((d) => d.id === id)?.name ?? `#${id}`);
  const roleName = (id: number) => roles.data?.find((r) => r.id === id)?.name ?? `#${id}`;
  return { departments, roles, deptName, roleName };
}
