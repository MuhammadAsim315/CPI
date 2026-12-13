// Browser-side API client. All calls go to this Next.js server (same origin),
// which attaches the session token and forwards them to the backend.

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

type ErrorBody = { error?: { code?: string; message?: string; details?: { loc?: unknown[]; msg?: string }[] } };

export function errorMessage(body: ErrorBody, status: number): ApiError {
  const err = body?.error;
  let message = err?.message ?? `Request failed (${status})`;
  if (!err && status === 413) message = "The file is too large for this server.";
  if (!err && (status === 502 || status === 503 || status === 504)) message = "The server is unavailable. Please try again shortly.";
  if (err?.code === "validation_error" && Array.isArray(err.details) && err.details.length) {
    message = err.details
      .map((d) => {
        const field = Array.isArray(d.loc) ? String(d.loc[d.loc.length - 1]) : "";
        return field && field !== "body" ? `${field.replaceAll("_", " ")}: ${d.msg}` : d.msg;
      })
      .join("; ");
  }
  return new ApiError(status, err?.code ?? "error", message, err?.details);
}

async function handle<T>(res: Response): Promise<T> {
  if (res.status === 401 && typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
    window.location.href = `/login?expired=1&next=${encodeURIComponent(window.location.pathname)}`;
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw errorMessage(body, res.status);
  return body as T;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && typeof init.body === "string") headers.set("Content-Type", "application/json");
  return handle<T>(await fetch(`/api/backend${path}`, { ...init, headers, credentials: "same-origin" }));
}

export async function authCall<T>(action: string, payload?: unknown): Promise<T> {
  const res = await fetch(`/api/auth/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: payload ? JSON.stringify(payload) : undefined,
    credentials: "same-origin",
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw errorMessage(body, res.status);
  return body as T;
}

/** Multipart upload with progress (fetch() cannot report upload progress). */
export function uploadWithProgress<T>(path: string, form: FormData, onProgress: (pct: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/backend${path}`);
    xhr.withCredentials = true;
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      let body: unknown = {};
      try {
        body = JSON.parse(xhr.responseText || "{}");
      } catch {
        /* non-JSON error page */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as T);
      else reject(errorMessage(body as ErrorBody, xhr.status));
    };
    xhr.onerror = () => reject(new ApiError(0, "network", "Network error - check your connection"));
    xhr.send(form);
  });
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function formatDate(iso: string | null | undefined, withTime = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return withTime
    ? d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : d.toLocaleDateString(undefined, { dateStyle: "medium" });
}
