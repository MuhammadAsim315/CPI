import "server-only";

import { cookies, headers as requestHeaders } from "next/headers";
import type { NextRequest } from "next/server";
import { cache } from "react";

import type { Me } from "./types";

/** httpOnly session cookie holding the backend JWT. JavaScript in the browser can never read it. */
export const SESSION_COOKIE = "cpi_session";

export const BACKEND_URL = (process.env.BACKEND_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
export const API_PREFIX = "/api/v1";

export function cookieOptions(maxAgeSeconds: number) {
  return {
    httpOnly: true, // not readable by JS -> token cannot be stolen by XSS
    // HTTPS-only in production. COOKIE_SECURE=false allows a plain-HTTP demo on a LAN IP (never in real use).
    secure: process.env.COOKIE_SECURE ? process.env.COOKIE_SECURE === "true" : process.env.NODE_ENV === "production",
    sameSite: "strict" as const, // never sent on cross-site requests -> CSRF protection
    path: "/",
    maxAge: maxAgeSeconds,
  };
}

/**
 * Headers proving to the backend that a call comes through this portal server:
 *  - X-Internal-Key: shared secret (BACKEND_API_KEY here = INTERNAL_API_KEY on the backend). Required
 *    when the API is reachable on a public URL (e.g. a tunnel used by a Vercel deployment).
 *  - X-Client-IP: the visitor's IP (Vercel sets x-forwarded-for itself, so it cannot be spoofed there),
 *    used by the backend for per-user rate limits and the audit log.
 * Server-only: the key never reaches browser code.
 */
export function gatewayHeaders(source?: Headers | NextRequest): Record<string, string> {
  const h: Record<string, string> = {};
  const key = process.env.BACKEND_API_KEY;
  if (key) h["X-Internal-Key"] = key;
  const hdrs = source instanceof Headers ? source : source?.headers;
  const ip = hdrs?.get("x-forwarded-for")?.split(",")[0]?.trim() || hdrs?.get("x-real-ip")?.trim();
  if (ip) h["X-Client-IP"] = ip;
  return h;
}

export async function getToken(): Promise<string | undefined> {
  return (await cookies()).get(SESSION_COOKIE)?.value;
}

/** Server-side call to the FastAPI backend with the user's token. */
export async function backendFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  for (const [k, v] of Object.entries(gatewayHeaders(await requestHeaders()))) headers.set(k, v);
  return fetch(`${BACKEND_URL}${API_PREFIX}${path}`, { ...init, headers, cache: "no-store" });
}

/** The logged-in user, or null if there is no valid session (expired / revoked / deactivated).
 *  Wrapped in React cache(): layouts and pages share one backend call per request. */
export const getMe = cache(async (): Promise<Me | null> => {
  if (!(await getToken())) return null;
  try {
    const res = await backendFetch("/auth/me");
    return res.ok ? ((await res.json()) as Me) : null;
  } catch {
    return null;
  }
});
