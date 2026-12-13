import type { NextRequest } from "next/server";

/**
 * CSRF defence in depth (the session cookie is already SameSite=Strict):
 * state-changing requests must carry an Origin header that matches this site.
 */
export function sameOrigin(req: NextRequest): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return false;
  const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host");
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export function forwardedFor(req: NextRequest): Record<string, string> {
  const xff = req.headers.get("x-forwarded-for");
  return xff ? { "X-Forwarded-For": xff } : {};
}
